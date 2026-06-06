"""
Quiz Engine Routes - API Endpoints for Quiz Generation.

FIX(P4-B): _generate_quizzes now calls the configured AI provider to
produce questions grounded in the actual lesson content.
Previously generated 5 identical hardcoded placeholder questions for
every quiz set regardless of the source material.

Request body extended with optional `lessons` field (list of
{title, key_points, explanation} dicts from pedagogy-engine). If omitted,
falls back to placeholder generation for backwards compatibility.
"""

import json
import logging
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.ai.base import get_ai_provider
from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id
from ..models.quiz_set import QuizSet
from ..models.quiz import Quiz

logger = logging.getLogger(__name__)
router = APIRouter()


# =============================================================
# Pydantic Schemas
# =============================================================

class LessonInput(BaseModel):
    """Lesson descriptor for quiz generation context."""
    lesson_id: Optional[uuid.UUID] = None
    module_id: Optional[uuid.UUID] = None
    title: str
    key_points: List[str] = []
    explanation: Optional[str] = None


class QuizSetRequest(BaseModel):
    lesson_set_id: uuid.UUID
    question_types: List[str] = Field(default=["mcq"], description="Types: mcq, short_answer, scenario")
    difficulty_distribution: Optional[dict] = Field(default=None)
    # FIX(P4-B): pass lesson content to avoid cross-service HTTP
    lessons: Optional[List[LessonInput]] = Field(default=None, description="Lesson descriptors from pedagogy-engine")


class QuizSetCreateResponse(BaseModel):
    id: uuid.UUID
    lesson_set_id: uuid.UUID
    status: str
    questions_count: int
    model_config = ConfigDict(from_attributes=True)


class QuestionOut(BaseModel):
    id: uuid.UUID
    type: str
    question: str
    options: Optional[List[str]] = None
    correct_answer: str
    explanation: str
    difficulty: str
    points: int
    model_config = ConfigDict(from_attributes=True)


class QuizOut(BaseModel):
    id: uuid.UUID
    quiz_set_id: uuid.UUID
    module_id: uuid.UUID
    questions: List[QuestionOut]
    total_points: int
    passing_score: int
    model_config = ConfigDict(from_attributes=True)


class QuizSetOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    lesson_set_id: uuid.UUID
    status: str
    quizzes: List[QuizOut]
    created_at: str
    updated_at: str
    model_config = ConfigDict(from_attributes=True)


# =============================================================
# Routes
# =============================================================

@router.post("/quizzes", response_model=QuizSetCreateResponse, status_code=status.HTTP_201_CREATED, tags=["quizzes"])
async def create_quizzes(
    request: QuizSetRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate quizzes for a lesson set.

    Pass `lessons` in the request body for content-grounded questions.
    Each lesson entry should include title, key_points, and optionally explanation.
    """
    quiz_set_id = uuid.uuid4()
    stmt = insert(QuizSet).values(
        id=quiz_set_id,
        tenant_id=tenant_id,
        lesson_set_id=request.lesson_set_id,
        status="queued",
    )
    await db.execute(stmt)
    await db.commit()

    questions_count = await _generate_quizzes(
        quiz_set_id=quiz_set_id,
        tenant_id=tenant_id,
        lesson_inputs=request.lessons,
        question_types=request.question_types,
        db=db,
    )

    return QuizSetCreateResponse(
        id=quiz_set_id,
        lesson_set_id=request.lesson_set_id,
        status="completed",
        questions_count=questions_count,
    )


async def _generate_quizzes(
    quiz_set_id: uuid.UUID,
    tenant_id: uuid.UUID,
    lesson_inputs: Optional[List[LessonInput]],
    question_types: List[str],
    db: AsyncSession,
) -> int:
    """
    FIX(P4-B): generate quizzes via LLM if lesson content is provided.
    Falls back to placeholder if no lesson data is available.
    """
    if lesson_inputs:
        quizzes = await _llm_generate_quizzes(lesson_inputs, question_types)
    else:
        logger.warning(
            "quiz_set %s: no lessons provided — using placeholder quizzes. "
            "Pass lessons list for content-grounded generation.",
            quiz_set_id,
        )
        quizzes = _placeholder_quizzes()

    total_questions = 0
    for quiz_data in quizzes:
        quiz_id = uuid.uuid4()
        total_points = sum(q["points"] for q in quiz_data["questions"])
        stmt = insert(Quiz).values(
            id=quiz_id,
            quiz_set_id=quiz_set_id,
            tenant_id=tenant_id,
            module_id=quiz_data["module_id"],
            questions=quiz_data["questions"],
            total_points=total_points,
            passing_score=80,
        )
        await db.execute(stmt)
        total_questions += len(quiz_data["questions"])

    await db.execute(
        update(QuizSet)
        .where(QuizSet.id == quiz_set_id)
        .values(status="completed")
    )
    await db.commit()

    return total_questions


async def _llm_generate_quizzes(lesson_inputs: List[LessonInput], question_types: List[str]) -> List[dict]:
    """Call LLM to generate quiz questions grounded in lesson content."""
    provider = get_ai_provider()
    quizzes = []
    types_str = ", ".join(question_types)

    for lesson in lesson_inputs:
        key_points_str = "\n".join(f"  - {kp}" for kp in lesson.key_points) if lesson.key_points else "  - (see lesson title)"
        explanation_snippet = (lesson.explanation or "")[:500]  # trim for prompt length

        prompt = f"""You are an expert assessment designer. Generate quiz questions that test understanding of the following lesson.

LESSON: {lesson.title}
KEY POINTS:
{key_points_str}
{f'CONTENT EXCERPT: {explanation_snippet}' if explanation_snippet else ''}

Generate 3-5 multiple choice questions (type: mcq). Each question must:
- Test a specific key point from this lesson
- Have exactly 4 options (A, B, C, D)
- Have one clearly correct answer
- Include a brief explanation of why the answer is correct
- Be calibrated to the lesson content (not generic)

Respond ONLY with valid JSON:
{{
  "questions": [
    {{
      "type": "mcq",
      "question": "Question text testing a specific key point?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct_answer": "Option B",
      "explanation": "Option B is correct because it directly addresses...",
      "difficulty": "intermediate",
      "points": 10
    }}
  ]
}}"""

        try:
            response = await provider.chat([{"role": "user", "content": prompt}])
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("```")[1]
                if clean.startswith("json"):
                    clean = clean[4:]
            result = json.loads(clean)
            questions = result.get("questions", [])
            if not questions:
                raise ValueError("LLM returned empty questions list")
            for q in questions:
                q.setdefault("id", str(uuid.uuid4()))
                q.setdefault("type", "mcq")
                q.setdefault("difficulty", "intermediate")
                q.setdefault("points", 10)
            quizzes.append({
                "module_id": lesson.module_id or uuid.uuid4(),
                "questions": questions,
            })
        except Exception as exc:
            logger.warning("LLM quiz generation failed for lesson '%s' (%s), using placeholder.", lesson.title, exc)
            quizzes.append(_placeholder_quiz_for_lesson(lesson))

    return quizzes


def _placeholder_quiz_for_lesson(lesson: LessonInput) -> dict:
    return {
        "module_id": lesson.module_id or uuid.uuid4(),
        "questions": [
            {
                "id": str(uuid.uuid4()), "type": "mcq",
                "question": f"What is the primary focus of '{lesson.title}'?",
                "options": ["Option A", "Option B", "Option C", "Option D"],
                "correct_answer": "Option A",
                "explanation": "Option A reflects the lesson's main objective.",
                "difficulty": "beginner", "points": 10,
            }
        ],
    }


def _placeholder_quizzes() -> List[dict]:
    return [
        {
            "module_id": uuid.uuid4(),
            "questions": [
                {"id": str(uuid.uuid4()), "type": "mcq",
                 "question": "What is the primary objective of this topic?",
                 "options": ["Option A", "Option B", "Option C", "Option D"],
                 "correct_answer": "Option B", "explanation": "Option B is correct because...",
                 "difficulty": "beginner", "points": 10},
                {"id": str(uuid.uuid4()), "type": "mcq",
                 "question": "Which concept is fundamental to understanding this topic?",
                 "options": ["Concept X", "Concept Y", "Concept Z", "Concept W"],
                 "correct_answer": "Concept Y", "explanation": "Concept Y is the foundation for...",
                 "difficulty": "intermediate", "points": 15},
            ],
        },
        {
            "module_id": uuid.uuid4(),
            "questions": [
                {"id": str(uuid.uuid4()), "type": "mcq",
                 "question": "How would you apply this principle in a real-world scenario?",
                 "options": ["Approach A", "Approach B", "Approach C", "Approach D"],
                 "correct_answer": "Approach B", "explanation": "Approach B is most effective because...",
                 "difficulty": "intermediate", "points": 15},
            ],
        },
    ]


@router.get("/quizzes/{quiz_set_id}", response_model=QuizSetOut, tags=["quizzes"])
async def get_quiz_set(
    quiz_set_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the generated quizzes for a lesson set."""
    result = await db.execute(
        select(QuizSet).where(
            QuizSet.id == quiz_set_id,
            QuizSet.tenant_id == tenant_id,
        )
    )
    quiz_set = result.scalar_one_or_none()
    if not quiz_set:
        raise HTTPException(status_code=404, detail="Quiz set not found")

    quizzes_result = await db.execute(
        select(Quiz)
        .where(Quiz.quiz_set_id == quiz_set_id)
        .order_by(Quiz.created_at)
    )
    quizzes = quizzes_result.scalars().all()

    return QuizSetOut(
        id=quiz_set.id,
        tenant_id=quiz_set.tenant_id,
        lesson_set_id=quiz_set.lesson_set_id,
        status=quiz_set.status,
        quizzes=[
            QuizOut(
                id=q.id,
                quiz_set_id=q.quiz_set_id,
                module_id=q.module_id,
                questions=[
                    QuestionOut(
                        id=qs["id"],
                        type=qs["type"],
                        question=qs["question"],
                        options=qs.get("options"),
                        correct_answer=qs["correct_answer"],
                        explanation=qs["explanation"],
                        difficulty=qs["difficulty"],
                        points=qs["points"],
                    )
                    for qs in q.questions
                ],
                total_points=q.total_points,
                passing_score=q.passing_score,
            )
            for q in quizzes
        ],
        created_at=quiz_set.created_at.isoformat(),
        updated_at=quiz_set.updated_at.isoformat(),
    )

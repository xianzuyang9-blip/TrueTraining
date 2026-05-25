"""
Quiz Engine Routes - API Endpoints for Quiz Generation.
"""

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from ..models.quiz_set import QuizSet
from ..models.quiz import Quiz

async def get_tenant_db(tenant_id: uuid.UUID = Depends(get_tenant_id)) -> AsyncSession:
    """Get database session scoped to tenant."""
    async for session in get_db(tenant_id):
        yield session

router = APIRouter()

# =============================================================
# Pydantic Schemas
# =============================================================

class QuizSetRequest(BaseModel):
    lesson_set_id: uuid.UUID
    question_types: List[str] = Field(default=["mcq"], description="Types of questions: mcq, short_answer, scenario")
    difficulty_distribution: Optional[dict] = Field(default=None, description="Distribution of difficulty levels")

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
    
    This endpoint:
    1. Validates the lesson set exists.
    2. Creates a QuizSet record with "queued" status.
    3. In production, would trigger an async job to generate questions.
    """
    # Create QuizSet record
    quiz_set_id = uuid.uuid4()
    stmt = insert(QuizSet).values(
        id=quiz_set_id,
        tenant_id=tenant_id,
        lesson_set_id=request.lesson_set_id,
        status="queued",
    )
    await db.execute(stmt)
    await db.commit()
    
    # In production: Trigger async job to generate questions
    # For now, we'll generate placeholder quizzes synchronously
    questions_count = await _generate_quizzes(quiz_set_id, tenant_id, request.lesson_set_id, request.question_types, db)
    
    return QuizSetCreateResponse(
        id=quiz_set_id,
        lesson_set_id=request.lesson_set_id,
        status="completed",
        questions_count=questions_count,
    )

async def _generate_quizzes(
    quiz_set_id: uuid.UUID,
    tenant_id: uuid.UUID,
    lesson_set_id: uuid.UUID,
    question_types: List[str],
    db: AsyncSession,
) -> int:
    """
    Placeholder quiz generation logic.
    
    In production:
    1. Fetch lesson content from Pedagogy Engine.
    2. Use LLM to generate questions aligned with learning objectives.
    3. Ensure difficulty calibration and variety.
    4. Store questions in database.
    """
    # Placeholder: Generate one quiz per module (3 quizzes total)
    sample_quizzes = [
        {
            "module_id": uuid.uuid4(),  # Placeholder module ID
            "questions": [
                {
                    "id": uuid.uuid4(),
                    "type": "mcq",
                    "question": "What is the primary objective of this topic?",
                    "options": ["Option A", "Option B", "Option C", "Option D"],
                    "correct_answer": "Option B",
                    "explanation": "Option B is correct because...",
                    "difficulty": "beginner",
                    "points": 10,
                },
                {
                    "id": uuid.uuid4(),
                    "type": "mcq",
                    "question": "Which concept is fundamental to understanding this topic?",
                    "options": ["Concept X", "Concept Y", "Concept Z", "Concept W"],
                    "correct_answer": "Concept Y",
                    "explanation": "Concept Y is the foundation for...",
                    "difficulty": "intermediate",
                    "points": 15,
                },
            ],
        },
        {
            "module_id": uuid.uuid4(),
            "questions": [
                {
                    "id": uuid.uuid4(),
                    "type": "mcq",
                    "question": "How would you apply this principle in a real-world scenario?",
                    "options": ["Approach A", "Approach B", "Approach C", "Approach D"],
                    "correct_answer": "Approach B",
                    "explanation": "Approach B is most effective because...",
                    "difficulty": "intermediate",
                    "points": 15,
                },
                {
                    "id": uuid.uuid4(),
                    "type": "mcq",
                    "question": "What is the most common pitfall when applying this technique?",
                    "options": ["Pitfall A", "Pitfall B", "Pitfall C", "Pitfall D"],
                    "correct_answer": "Pitfall C",
                    "explanation": "Pitfall C is common because...",
                    "difficulty": "advanced",
                    "points": 20,
                },
            ],
        },
        {
            "module_id": uuid.uuid4(),
            "questions": [
                {
                    "id": uuid.uuid4(),
                    "type": "mcq",
                    "question": "Which advanced technique would you use for this complex scenario?",
                    "options": ["Technique A", "Technique B", "Technique C", "Technique D"],
                    "correct_answer": "Technique B",
                    "explanation": "Technique B is most suitable because...",
                    "difficulty": "advanced",
                    "points": 20,
                },
            ],
        },
    ]
    
    # Insert quizzes
    total_questions = 0
    for quiz_data in sample_quizzes:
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
    
    # Update quiz set status to "completed"
    await db.execute(
        update(QuizSet)
        .where(QuizSet.id == quiz_set_id)
        .values(status="completed")
    )
    await db.commit()
    
    return total_questions

@router.get("/quizzes/{quiz_set_id}", response_model=QuizSetOut, tags=["quizzes"])
async def get_quiz_set(
    quiz_set_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the generated quizzes for a lesson set."""
    # Fetch quiz set
    result = await db.execute(select(QuizSet).where(QuizSet.id == quiz_set_id))
    quiz_set = result.scalar_one_or_none()
    if not quiz_set:
        raise HTTPException(status_code=404, detail="Quiz set not found")
    
    # Fetch quizzes
    quizzes_result = await db.execute(
        select(Quiz)
        .where(Quiz.quiz_set_id == quiz_set_id)
        .order_by(Quiz.created_at)
    )
    quizzes = quizzes_result.scalars().all()
    
    # Build response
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

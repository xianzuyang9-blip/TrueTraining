# Quiz Engine Service

The **Quiz Engine** generates assessments aligned with curriculum modules and learning objectives.

## Responsibilities

1. **Question Generation**
   - Create multiple-choice questions (MCQs)
   - Generate short-answer questions
   - Produce scenario-based questions

2. **Difficulty Calibration**
   - Align questions with module difficulty
   - Ensure progressive challenge
   - Balance knowledge recall vs. application

3. **Scoring & Validation**
   - Define answer validation rules
   - Calculate mastery scores
   - Provide feedback for incorrect answers

## API Endpoints

### `POST /quizzes`
Generate quizzes for a lesson set.

**Request:**
```json
{
  "lesson_set_id": "uuid",
  "question_types": ["mcq", "short_answer"],
  "difficulty_distribution": {
    "beginner": 0.3,
    "intermediate": 0.5,
    "advanced": 0.2
  }
}
```

**Response:**
```json
{
  "quiz_set_id": "uuid",
  "status": "queued",
  "questions_count": 15
}
```

### `GET /quizzes/{id}`
Retrieve generated quizzes.

**Response:**
```json
{
  "id": "uuid",
  "lesson_set_id": "uuid",
  "quizzes": [
    {
      "id": "uuid",
      "module_id": "uuid",
      "questions": [
        {
          "id": "uuid",
          "type": "mcq",
          "question": "What is the primary function of X?",
          "options": ["A", "B", "C", "D"],
          "correct_answer": "B",
          "explanation": "...",
          "difficulty": "intermediate",
          "points": 10
        }
      ]
    }
  ]
}
```

## Data Model

### QuizSet
- `id`: UUID
- `lesson_set_id`: UUID
- `status`: "queued" | "generating" | "completed" | "failed"
- `created_at`: datetime

### Quiz
- `id`: UUID
- `quiz_set_id`: UUID
- `module_id`: UUID
- `questions`: JSONB (array of questions)
- `total_points`: int
- `passing_score`: int

### Question
- `id`: UUID
- `type`: "mcq" | "short_answer" | "scenario"
- `question_text`: string
- `options`: string[] (for MCQs)
- `correct_answer`: string
- `explanation`: string
- `difficulty`: string
- `points`: int

## Integration Points

- **Pedagogy Engine**: Receives lesson content
- **Module Renderer**: Passes quizzes for final packaging
- **Governance Service**: Emits audit events for question generation

## Implementation Notes

- Use LLMs for question generation with strict validation
- Ensure questions are aligned with learning objectives
- Support adaptive difficulty (adjust based on user performance)
- Cache questions to avoid regeneration
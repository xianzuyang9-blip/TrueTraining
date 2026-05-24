# Pedagogy Engine Service

The **Pedagogy Engine** transforms curriculum modules into teachable lessons with appropriate scaffolding, examples, and explanations.

## Responsibilities

1. **Lesson Generation**
   - Convert module objectives into lesson content
   - Generate examples and analogies
   - Create step-by-step explanations

2. **Scaffolding**
   - Adjust complexity based on target audience
   - Provide prerequisite support
   - Build conceptual bridges

3. **Content Formatting**
   - Structure content for interactive delivery
   - Generate visual aids (text-based diagrams)
   - Prepare for multiple output formats

## API Endpoints

### `POST /lessons`
Generate lessons for a curriculum.

**Request:**
```json
{
  "curriculum_id": "uuid",
  "module_ids": ["uuid1", "uuid2"]
}
```

**Response:**
```json
{
  "lesson_set_id": "uuid",
  "status": "queued",
  "lessons_count": 5
}
```

### `GET /lessons/{id}`
Retrieve generated lessons.

**Response:**
```json
{
  "id": "uuid",
  "curriculum_id": "uuid",
  "lessons": [
    {
      "id": "uuid",
      "module_id": "uuid",
      "title": "Introduction to Concept A",
      "content": {
        "explanation": "...",
        "examples": [...],
        "key_points": [...],
        "visual_aids": [...]
      },
      "estimated_read_time_minutes": 10
    }
  ]
}
```

## Data Model

### LessonSet
- `id`: UUID
- `curriculum_id`: UUID
- `status`: "queued" | "generating" | "completed" | "failed"
- `created_at`: datetime

### Lesson
- `id`: UUID
- `lesson_set_id`: UUID
- `module_id`: UUID
- `title`: string
- `content`: JSONB (structured content)
- `estimated_read_time_minutes`: int

## Integration Points

- **Curriculum Engine**: Receives curriculum structure
- **Quiz Engine**: Passes lessons for assessment generation
- **Module Renderer**: Passes lessons for final packaging

## Implementation Notes

- Use LLMs for content generation with strict prompts
- Cache generated lessons to avoid regeneration
- Support multiple content formats (Markdown, HTML, JSON)
- Enforce pedagogical best practices (scaffolding, examples)
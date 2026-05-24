# Module Renderer Service

The **Module Renderer** is the final stage that packages curriculum, lessons, and quizzes into a publishable "Republic Format" training module.

## Responsibilities

1. **Package Assembly**
   - Combine curriculum, lessons, and quizzes
   - Generate visualization graphs (flowcharts, concept maps)
   - Add metadata and versioning

2. **Format Conversion**
   - Produce JSON export ("Republic Format")
   - Generate HTML/Markdown previews
   - Prepare for multiple delivery platforms

3. **Final Validation**
   - Ensure all components are present
   - Validate data integrity
   - Confirm tenant isolation

## API Endpoints

### `POST /packages`
Generate a training package.

**Request:**
```json
{
  "curriculum_id": "uuid",
  "lesson_set_id": "uuid",
  "quiz_set_id": "uuid",
  "format": "json"
}
```

**Response:**
```json
{
  "package_id": "uuid",
  "status": "queued",
  "download_url": "/packages/{id}/download"
}
```

### `GET /packages/{id}`
Retrieve package metadata.

**Response:**
```json
{
  "id": "uuid",
  "curriculum_id": "uuid",
  "status": "completed",
  "created_at": "2026-05-24T10:00:00Z",
  "size_bytes": 1024000
}
```

### `GET /packages/{id}/download`
Download the complete training package.

**Response:**
```json
{
  "curriculum_id": "uuid",
  "tenant_id": "uuid",
  "source_document": "document.pdf",
  "version": "1.0",
  "modules": [...],
  "quizzes": [...],
  "flow_graph": {
    "nodes": [...],
    "edges": [...]
  },
  "audit_trail": [...]
}
```

## Data Model

### TrainingPackage
- `id`: UUID
- `tenant_id`: UUID
- `curriculum_id`: UUID
- `lesson_set_id`: UUID
- `quiz_set_id`: UUID
- `status`: "queued" | "generating" | "completed" | "failed"
- `version`: string
- `created_at`: datetime
- `size_bytes`: int

## Republic Format Schema

```json
{
  "curriculum_id": "uuid",
  "tenant_id": "uuid",
  "source_document": "string",
  "version": "1.0",
  "modules": [
    {
      "module_id": "uuid",
      "title": "string",
      "objectives": ["string"],
      "content": {
        "explanation": "string",
        "examples": ["string"],
        "key_points": ["string"]
      },
      "quiz": [
        {
          "question": "string",
          "options": ["string"],
          "correct_answer": "string",
          "explanation": "string"
        }
      ],
      "mastery_rules": {
        "passing_score": 80,
        "max_attempts": 3
      }
    }
  ],
  "flow_graph": {
    "nodes": [
      {
        "id": "module_1",
        "label": "Introduction",
        "type": "module"
      }
    ],
    "edges": [
      {
        "from": "module_1",
        "to": "module_2",
        "type": "prerequisite"
      }
    ]
  },
  "audit_trail": [
    {
      "timestamp": "2026-05-24T10:00:00Z",
      "event": "curriculum_generated",
      "correlation_id": "uuid"
    }
  ]
}
```

## Integration Points

- **Curriculum Engine**: Receives curriculum structure
- **Pedagogy Engine**: Receives lessons
- **Quiz Engine**: Receives quizzes
- **Governance Service**: Emits final audit event
- **Notification Service**: Notifies when package is ready

## Implementation Notes

- Use JSON Schema for validation
- Support multiple output formats (JSON, HTML, PDF)
- Generate Mermaid-compatible diagrams for visualization
- Ensure idempotent generation (same input = same output)
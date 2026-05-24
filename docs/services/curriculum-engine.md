# Curriculum Engine Service

The **Curriculum Engine** is responsible for transforming structured knowledge (from the Analysis Engine) into a pedagogically sound curriculum.

## Responsibilities

1. **Knowledge Structuring**
   - Identify key concepts and relationships
   - Build topic hierarchy
   - Determine prerequisite chains

2. **Learning Path Sequencing**
   - Order modules by difficulty and dependency
   - Define learning objectives per module
   - Establish mastery criteria

3. **Curriculum Output**
   - Generate JSON curriculum structure
   - Include metadata (version, tenant_id, source)
   - Provide visualization hints (flowcharts, concept maps)

## API Endpoints

### `POST /curricula`
Start a new curriculum generation job.

**Request:**
```json
{
  "analysis_id": "uuid",
  "target_audience": "beginner|intermediate|advanced",
  "duration_hours": 8
}
```

**Response:**
```json
{
  "curriculum_id": "uuid",
  "status": "queued",
  "modules_count": 5
}
```

### `GET /curricula/{id}`
Retrieve the generated curriculum.

**Response:**
```json
{
  "id": "uuid",
  "tenant_id": "uuid",
  "source_analysis_id": "uuid",
  "modules": [
    {
      "id": "uuid",
      "title": "Introduction to Topic X",
      "objectives": ["Understand concept A", "Apply concept B"],
      "difficulty": "beginner",
      "prerequisites": [],
      "estimated_duration_minutes": 30
    }
  ],
  "learning_path": {
    "nodes": [...],
    "edges": [...]
  }
}
```

## Data Model

### Curriculum
- `id`: UUID
- `tenant_id`: UUID
- `source_analysis_id`: UUID
- `status`: "queued" | "generating" | "completed" | "failed"
- `target_audience`: string
- `created_at`: datetime
- `updated_at`: datetime

### Module
- `id`: UUID
- `curriculum_id`: UUID
- `title`: string
- `objectives`: string[]
- `difficulty`: string
- `prerequisites`: UUID[] (module IDs)
- `estimated_duration_minutes`: int

## Integration Points

- **Analysis Engine**: Receives structured knowledge output
- **Governance Service**: Emits audit events for each generation step
- **Pedagogy Engine**: Passes curriculum for lesson generation
- **Quiz Engine**: Passes modules for assessment generation

## Implementation Notes

- Use existing event bus for asynchronous processing
- Store curriculum in PostgreSQL (JSONB column for flexibility)
- Support versioning (multiple curriculum versions per source)
- Enforce tenant isolation at DB level (RLS policies)
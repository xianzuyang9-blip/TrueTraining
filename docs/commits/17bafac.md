# Commit 17bafac - AI Provider Implementation & Critical Wiring Fixes

## Summary
Implemented core AI/LLM infrastructure and fixed critical wiring issues that were blocking the entire analysis pipeline from functioning.

## What Was Intended
1. Enable real LLM calls throughout the platform (replacing placeholder logic)
2. Fix broken imports and database operations
3. Ensure agents receive actual document content for processing

## Files Changed

### New Files:
- `shared/ai/anthropic.py` - Complete Anthropic Claude provider implementation

### Modified Files:
1. **shared/ai/base.py**
   - Added `complete()` abstract method for text completion
   - Added `chat()` abstract method for conversational AI
   - Updated `get_ai_provider()` to support Anthropic provider

2. **shared/ai/openai.py**
   - Added `chat_model` parameter to constructor
   - Implemented `complete()` method using chat completions API
   - Implemented `chat()` method with proper message handling

3. **services/analysis-engine/app/routes/analyses.py**
   - Fixed chunk retrieval: now queries DB for actual DocumentChunk records
   - Added chunk_texts extraction and validation
   - Updated agent.run() calls to pass chunk_texts
   - Added handling for documents with no chunks

4. **services/analysis-engine/app/agents/base.py**
   - Updated `run()` signature to include `chunk_texts: list[str]` parameter
   - Updated `validate_input()` signature to include `chunk_texts` parameter

5. **services/analysis-engine/app/agents/summarizer.py**
   - Replaced placeholder logic with real LLM calls
   - Added proper prompt engineering for summarization
   - Implements JSON response parsing
   - Uses target_audience context for adaptive summarization

6. **services/ingestion-service/app/celery_worker.py**
   - Fixed import: `publish_event` → `get_event_bus`
   - Updated event publishing to use EventBus class properly
   - Added BaseEvent and EventType imports

7. **services/governance-service/app/routes/audit_events.py**
   - Changed `await db.flush()` to `await db.commit()` on line 87
   - Ensures audit events are persisted to database

## What Was Left Undone
- ConceptMapperAgent still uses placeholder logic (next priority)
- QuizGeneratorAgent still uses placeholder logic (next priority)
- Auth middleware cookie/localStorage mismatch not fixed
- Login API path routing not fixed
- ui-web not added to docker-compose
- Document upload page not created
- Pipeline status page not created

## Testing Notes
- Requires OPENAI_API_KEY or ANTHROPIC_API_KEY environment variables
- SummarizerAgent now makes real API calls - monitor token usage
- Chunk retrieval depends on ingestion-service having processed documents

## Next Steps
Continue down priority list:
1. Implement ConceptMapperAgent with real LLM calls
2. Implement QuizGeneratorAgent with real LLM calls
3. Fix auth middleware/token storage mismatch
4. Fix login API path routing
5. Add ui-web to docker-compose

---

# Principal Engineer Code Review — Commit 17bafac

## Review Verdict: **Needs Fixes → Resolved**

All critical and medium issues identified in this review have been remediated in the Principal Engineer's subsequent sweep. See below for the full list of fixes applied.

## Critical Bugs (Will Cause Runtime Failures)

### 1. Missing `DocumentChunk` import in `analyses.py` (RUNTIME BLOCKER)
**File:** `services/analysis-engine/app/routes/analyses.py:163`
**Issue:** The route queries `DocumentChunk` on lines 163-165 but the model is never imported. This will raise `NameError` at runtime on any analysis request.
**Fix needed:** Either create a read-only `DocumentChunk` model in the analysis-engine models directory (mapped to the existing `document_chunks` table) or import it from a shared location.

### 2. `ConceptMapperAgent` method signature mismatch (RUNTIME BLOCKER)
**File:** `services/analysis-engine/app/agents/concept_mapper.py:15`
**Issue:** The base class `run()` was updated to include `chunk_texts: list[str]`, but `ConceptMapperAgent.run()` still uses the old 3-parameter signature `(document_id, chunk_ids, context)`. The orchestrator calls `run(document_id, chunk_ids, chunk_texts, context)` — this will fail with `TypeError`.
**Same issue for `validate_input()`** on line 49 — missing `chunk_texts` parameter.

### 3. `QuizGeneratorAgent` method signature mismatch (RUNTIME BLOCKER)
**File:** `services/analysis-engine/app/agents/quiz_generator.py:15`
**Issue:** Same pattern — `run()` and `validate_input()` signatures not updated to match the base class. Both will fail at runtime when called by the orchestrator.

## Medium Issues

### 4. Outdated docstring in `summarizer.py`
**File:** `services/analysis-engine/app/agents/summarizer.py:2-6`
Module docstring still reads "This is a placeholder implementation" despite now making real LLM calls. Update to accurately describe the agent.

### 5. Inline `import json` in `summarizer.py`
**File:** `services/analysis-engine/app/agents/summarizer.py:51`
`import json` is inside the `run()` method. Move to top-level imports. Also move the lazy `from shared.ai.base import get_ai_provider` import to the top.

### 6. Placeholder values in governance events
**File:** `services/analysis-engine/app/routes/analyses.py:201-203`
Governance events are published with `ai_model="placeholder-model-v1"` and `ai_provider="local"` even though real LLM calls are being made. Should use the actual provider's name and model.

### 7. Placeholder model/provider in `Analysis` insert
**File:** `services/analysis-engine/app/routes/analyses.py:137`
The `Analysis` record is created with placeholder model/provider values.

### 8. Bare `except:` in `summarizer.py`
**File:** `services/analysis-engine/app/agents/summarizer.py:50`
Uses bare `except:` which catches `KeyboardInterrupt` and `SystemExit`. Should use `except json.JSONDecodeError:`.

## Design Observations (Not Urgent)

### 9. Token tracking is inaccurate
**File:** `services/analysis-engine/app/routes/analyses.py:222`
`input_tokens` and `output_tokens` are set to the same value. The `chat()` method returns only `str`, not usage metadata. To fix, `chat()` would need a richer return type or token tracking at the provider level.

### 10. `ConceptMapperAgent` and `QuizGeneratorAgent` still use placeholder logic
As noted in the original summary — next priority. Also need signature fixes from #2 and #3 above.

### 11. Anthropic `embed()` silently falls back to OpenAI
**File:** `shared/ai/anthropic.py:32`
AnthropicProvider uses OpenAI's API for embeddings (Anthropic has no embedding API). Should log this clearly.

### 12. OpenAIProvider passes `**kwargs` directly to API payload
**File:** `shared/ai/openai.py:85,105`
Raw `**kwargs` in the JSON payload could inject unintended parameters (e.g., `timeout` or `headers`). Consider filtering to only known OpenAI API params.

### 13. No tests for AI providers
There are zero tests for `shared/ai/`. Add unit tests for `OpenAIProvider` and `AnthropicProvider`.

## Fix Priority
1. **P0 (blocking):** Items 1-3 — will crash at runtime
2. **P1:** Items 4-8 — correctness and polish
3. **P2:** Items 9-13 — design improvements and test coverage
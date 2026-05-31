# Commit 5bbabdc - Deduplication, Celery Fixes & Docker Improvements

## Summary
Added request deduplication to prevent duplicate processing, fixed Celery event bus initialization, and improved Docker Compose service dependencies for more reliable startup.

## What Was Intended
1. Prevent duplicate document uploads from being processed
2. Fix Celery workers to properly initialize event bus
3. Ensure services start in correct order with health checks

## Files Changed

### New Files:

1. **shared/middleware/deduplication.py**
   - RequestDeduplicator class with Redis backend
   - SHA256-based request fingerprinting
   - Atomic check-and-mark operation
   - Configurable TTL (default 1 hour)
   - init_deduplicator() and get_deduplicator() helpers

### Modified Files:

2. **services/ingestion-service/app/routes/documents.py**
   - Added _check_duplicate_upload() helper
   - Check for duplicates before processing upload
   - Returns 409 Conflict if duplicate detected
   - Dedup key includes tenant_id, filename, and file size

3. **services/ingestion-service/app/celery_worker.py**
   - Added event bus initialization in _process_document_in_db()
   - Properly connects before processing
   - Disconnects in finally block
   - Uses REDIS_URL from environment

4. **docker-compose.yml**
   - ui-web now waits for api-gateway health check
   - Proper dependency chain established
   - No more race conditions on startup

## Deduplication Logic

### How It Works:
```python
# Generate unique key from request
key = f"dedup:document_upload:{tenant_id}:{hash(filename+size)}"

# Atomic check-and-set
if redis.set(key, "1", nx=True, ex=3600):
    # First request - process it
else:
    # Duplicate - reject with 409
```

### Example Scenario:
```
User uploads file.pdf (1.2MB) at 10:00:00 → 201 Created
User uploads file.pdf (1.2MB) at 10:00:05 → 409 Conflict
User uploads file.pdf (1.2MB) at 11:00:05 → 201 Created (TTL expired)
```

## What Was Left Undone
- No deduplication for other endpoints (only document upload)
- No UI indication of duplicate detection
- No way to force reprocessing of duplicates
- No metrics on duplicate rejection rate
- Celery worker doesn't reconnect bus on failure

## Testing Notes
- Deduplication requires Redis
- TTL can be adjusted via constructor
- Test with: `curl -F "file=@doc.pdf" ...` twice rapidly
- Second request should return 409

## Configuration

### Deduplication:
- `REDIS_URL=redis://redis:6379`
- TTL: 3600 seconds (1 hour) - hardcoded

### Celery Event Bus:
- `REDIS_URL=redis://redis:6379`
- Auto-connects on task execution

## Next Steps
1. Add deduplication to analysis endpoint
2. Add UI toast notification for duplicates
3. Add "force reprocess" option
4. Track duplicate metrics
5. Add Redis connection retry logic
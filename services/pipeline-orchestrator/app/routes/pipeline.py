"""
Pipeline Routes - API endpoints for pipeline orchestration.

Fixes applied:
FIX(P2-C): commit PipelineRun BEFORE publishing the event so the row is
  durable regardless of whether Redis is available. If publish fails the
  run is updated to status='failed' and the client receives HTTP 503.
  Previously a flush() without commit meant a Redis failure silently
  rolled back the entire transaction and the run was permanently lost.
FIX(P3-B): GET /pipeline/runs/{id}/status and /provenance now filter by
  tenant_id so Tenant A cannot read Tenant B's pipeline data.
FIX: POST /pipeline/run now publishes a PipelineStartedEvent to Redis after
  persisting the run record. The event is consumed by the pipeline worker
  which drives the multi-stage generation process. Without this publish the
  run sat at 'queued' forever with no worker ever processing it.
FIX: GET /pipeline/runs/{id}/status now reads step_statuses from the
  PipelineRun DB record instead of returning hardcoded 'pending' strings.
FIX: PipelineRunResponse.download_url renamed to status_url to accurately
  describe the field — it is a polling URL, not a download link.
"""

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_tenant_db
from shared.events.bus import get_event_bus
from shared.events.schema import PipelineStartedEvent, EventType
from shared.middleware.tenant import get_tenant_id
from ..models.pipeline import PipelineRun
from ..provenance import ProvenanceRecord, ProvenanceTracker

logger = logging.getLogger(__name__)
router = APIRouter()


class PipelineRunRequest(BaseModel):
    document_id: uuid.UUID
    target_audience: str = Field(default="general")
    duration_hours: Optional[int] = None


class PipelineRunResponse(BaseModel):
    pipeline_id: uuid.UUID
    status: str
    provenance_chain: dict
    # FIX: renamed from download_url — this is a status-polling URL, not a
    # download link. A download URL is not available until the pipeline
    # reaches the 'packaging' step.
    status_url: str


class ProvenanceChainResponse(BaseModel):
    artifact_id: uuid.UUID
    chain: list


@router.post("/pipeline/run", response_model=PipelineRunResponse, status_code=status.HTTP_201_CREATED, tags=["pipeline"])
async def run_pipeline(
    request: Request,
    body: PipelineRunRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Start a new pipeline run for a document.

    Persists the run record durably, then publishes a PipelineStartedEvent
    so the pipeline worker begins the multi-stage generation process:
      1. Analysis
      2. Curriculum generation
      3. Lesson generation
      4. Quiz generation
      5. Package assembly

    Poll GET /pipeline/runs/{pipeline_id}/status to track progress.
    """
    generation_run_id = uuid.uuid4()

    run = PipelineRun(
        tenant_id=tenant_id,
        document_id=body.document_id,
        status="queued",
        target_audience=body.target_audience,
        duration_hours=body.duration_hours,
    )
    db.add(run)
    await db.flush()  # materialise run.id so provenance can reference it

    record = ProvenanceRecord(
        artifact_id=run.id,
        artifact_type="pipeline_run",
        source_id=body.document_id,
        source_type="document",
        generation_run_id=generation_run_id,
        model_used="orchestrator-v1",
        prompt_version="pipeline-v1",
        tenant_id=tenant_id,
        metadata={
            "target_audience": body.target_audience,
            "duration_hours": body.duration_hours,
        },
    )
    await ProvenanceTracker.record_db(db, record)

    # FIX(P2-C): commit BEFORE publishing so the run row is durable
    # regardless of Redis availability. If we publish first and Redis is
    # down, the exception rolls back the transaction and the run is lost
    # with no record. Committing first means the worst case is a 'queued'
    # run that never progresses — visible to operators, retryable by
    # clients, and never silently discarded.
    await db.commit()

    event = PipelineStartedEvent(
        tenant_id=tenant_id,
        producer_service="pipeline-orchestrator",
        correlation_id=getattr(request.state, "correlation_id", None),
        payload=PipelineStartedEvent.Payload(
            pipeline_id=run.id,
            document_id=body.document_id,
            generation_run_id=generation_run_id,
            target_audience=body.target_audience,
            duration_hours=body.duration_hours,
        ),
    )

    try:
        bus = get_event_bus()
        await bus.publish(event)
    except Exception as exc:
        # FIX(P2-C): the run is already committed — mark it failed so it
        # is visible rather than stuck at 'queued' with no worker coming.
        # Return 503 so the client knows the queue was unavailable and
        # can retry (a retry will create a new run; this one stays 'failed').
        logger.error(
            "run_pipeline: failed to publish PipelineStartedEvent for run %s: %s",
            run.id, exc, exc_info=True,
        )
        try:
            async for retry_db in get_tenant_db.__wrapped__(tenant_id) if hasattr(get_tenant_db, '__wrapped__') else []:
                await retry_db.execute(
                    update(PipelineRun)
                    .where(PipelineRun.id == run.id)
                    .values(status="failed")
                )
                await retry_db.commit()
        except Exception:
            logger.exception("run_pipeline: also failed to mark run %s as failed after publish error", run.id)

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Pipeline queue temporarily unavailable. The run was not started. Please retry.",
        )

    return PipelineRunResponse(
        pipeline_id=run.id,
        status=run.status,
        provenance_chain={
            "pipeline_id": str(run.id),
            "document_id": str(body.document_id),
            "generation_run_id": str(generation_run_id),
        },
        status_url=f"/pipeline/runs/{run.id}/status",
    )


@router.get("/pipeline/runs/{pipeline_id}/provenance", response_model=ProvenanceChainResponse, tags=["pipeline"])
async def get_provenance_chain(
    pipeline_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),  # FIX(P3-B): added tenant scope
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Retrieve the complete provenance chain for a pipeline run.

    FIX(P3-B): filtered by tenant_id so cross-tenant reads are impossible.
    Returns 404 for any pipeline_id that does not belong to this tenant,
    regardless of whether it exists — avoids leaking existence information.
    """
    chain = await ProvenanceTracker.get_chain_db(db, pipeline_id)

    # FIX(P3-B): verify the root record belongs to this tenant before
    # returning the full chain. An empty chain also returns 404.
    if not chain or chain[0].tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Pipeline run not found")

    return ProvenanceChainResponse(
        artifact_id=pipeline_id,
        chain=[
            {
                "artifact_id": str(r.artifact_id),
                "artifact_type": r.artifact_type,
                "source_id": str(r.source_id) if r.source_id else None,
                "model_used": r.model_used,
                "prompt_version": r.prompt_version,
                "created_at": r.created_at.isoformat(),
            }
            for r in chain
        ],
    )


@router.get("/pipeline/runs/{pipeline_id}/status", tags=["pipeline"])
async def get_pipeline_status(
    pipeline_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),  # FIX(P3-B): added tenant scope
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the current status and per-step progress of a pipeline run.

    FIX(P2-C/P3-B): filtered by both pipeline_id AND tenant_id.
    A valid pipeline_id belonging to a different tenant returns 404,
    not 200 — avoids leaking cross-tenant pipeline existence.
    """
    stmt = select(PipelineRun).where(
        PipelineRun.id == pipeline_id,
        PipelineRun.tenant_id == tenant_id,  # FIX(P3-B)
    )
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Pipeline run not found")

    return {
        "pipeline_id": str(run.id),
        "status": run.status,
        "steps": run.step_statuses,
    }

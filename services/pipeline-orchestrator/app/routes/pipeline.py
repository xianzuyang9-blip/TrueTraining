"""
Pipeline Routes - API endpoints for pipeline orchestration.

Fixes applied:
FIX: POST /pipeline/run now publishes a PipelineStartedEvent to Redis after
  persisting the run record. The event is consumed by the pipeline worker
  which drives the multi-stage generation process. Without this publish the
  run sat at 'queued' forever with no worker ever processing it.
FIX: GET /pipeline/runs/{id}/status now reads step_statuses from the
  PipelineRun DB record instead of returning hardcoded 'pending' strings.
FIX: PipelineRunResponse.download_url renamed to status_url to accurately
  describe the field — it is a polling URL, not a download link.
"""

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_tenant_db
from shared.events.bus import get_event_bus
from shared.events.schema import PipelineStartedEvent, EventType
from shared.middleware.tenant import get_tenant_id
from ..models.pipeline import PipelineRun
from ..provenance import ProvenanceRecord, ProvenanceTracker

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

    This endpoint persists the run, records initial provenance, then
    publishes a PipelineStartedEvent to Redis so the pipeline worker can
    begin the multi-stage generation process:
      1. Analysis (summarizer, concept mapper, quiz generator)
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
    await db.flush()  # materialise run.id before publishing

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

    # FIX: publish PipelineStartedEvent so the pipeline worker picks up
    # this run. Without this publish the run sits at 'queued' indefinitely.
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
    bus = get_event_bus()
    await bus.publish(event)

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
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Retrieve the complete provenance chain for a pipeline run.

    This shows the complete source-to-artifact chain:
    Document → Analysis → Curriculum → Lessons → Quizzes → Package
    """
    chain = await ProvenanceTracker.get_chain_db(db, pipeline_id)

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
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the current status and per-step progress of a pipeline run.

    FIX: step_statuses is now read from the PipelineRun DB record so this
    endpoint reflects real worker progress. Workers update individual keys
    in the step_statuses JSONB column (e.g. {"analysis": "running"}) as
    each stage begins, completes, or fails.
    """
    stmt = select(PipelineRun).where(PipelineRun.id == pipeline_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Pipeline run not found")

    return {
        "pipeline_id": str(run.id),
        "status": run.status,
        "steps": run.step_statuses,
    }

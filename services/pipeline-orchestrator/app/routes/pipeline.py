"""
Pipeline Routes - API endpoints for pipeline orchestration.
"""

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from shared.middleware.tenant import get_tenant_id
from ..provenance import ProvenanceRecord, PromptRegistry, ProvenanceTracker, GenerationMetrics

router = APIRouter()

class PipelineRunRequest(BaseModel):
    document_id: uuid.UUID
    target_audience: str = Field(default="general")
    duration_hours: Optional[int] = None

class PipelineRunResponse(BaseModel):
    pipeline_id: uuid.UUID
    status: str
    provenance_chain: dict
    download_url: str

class ProvenanceChainResponse(BaseModel):
    artifact_id: uuid.UUID
    chain: list

@router.post("/pipeline/run", response_model=PipelineRunResponse, status_code=status.HTTP_201_CREATED, tags=["pipeline"])
async def run_pipeline(
    request: PipelineRunRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
):
    """
    Start a new pipeline run for a document.
    
    This endpoint orchestrates the full document-to-training pipeline:
    1. Analysis (summarizer, concept mapper, quiz generator)
    2. Curriculum generation
    3. Lesson generation
    4. Quiz generation
    5. Package assembly
    
    Returns the pipeline ID and download URL for the final package.
    """
    # Create provenance record for this run
    pipeline_id = uuid.uuid4()
    generation_run_id = uuid.uuid4()
    
    record = ProvenanceRecord(
        artifact_id=pipeline_id,
        artifact_type="pipeline_run",
        source_id=request.document_id,
        source_type="document",
        generation_run_id=generation_run_id,
        model_used="orchestrator-v1",
        prompt_version="pipeline-v1",
        tenant_id=tenant_id,
        metadata={
            "target_audience": request.target_audience,
            "duration_hours": request.duration_hours,
        },
    )
    
    ProvenanceTracker.record(record)
    
    # In production: Trigger async pipeline execution
    # For now, return a placeholder response
    return PipelineRunResponse(
        pipeline_id=pipeline_id,
        status="queued",
        provenance_chain={
            "pipeline_id": str(pipeline_id),
            "document_id": str(request.document_id),
            "generation_run_id": str(generation_run_id),
        },
        download_url=f"/pipeline/runs/{pipeline_id}/status",
    )

@router.get("/pipeline/runs/{pipeline_id}/provenance", response_model=ProvenanceChainResponse, tags=["pipeline"])
async def get_provenance_chain(
    pipeline_id: uuid.UUID,
):
    """
    Retrieve the complete provenance chain for a pipeline run.
    
    This shows the complete source-to-artifact chain:
    Document → Analysis → Curriculum → Lessons → Quizzes → Package
    """
    chain = ProvenanceTracker.get_chain(pipeline_id)
    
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
async def get_pipeline_status(pipeline_id: uuid.UUID):
    """Retrieve the current status of a pipeline run."""
    # In production, fetch from database
    return {
        "pipeline_id": str(pipeline_id),
        "status": "queued",
        "steps": {
            "analysis": "pending",
            "curriculum": "pending",
            "lessons": "pending",
            "quizzes": "pending",
            "packaging": "pending",
        },
    }
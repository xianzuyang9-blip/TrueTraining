"""
Analysis Engine Routes - API Endpoints for Analysis Orchestration.
"""

import logging
import os
import uuid
from typing import Dict, List, Optional, Type

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType
from ..models.analysis import Analysis
from ..models.agent_turn import AgentTurn
from ..models.chunk import DocumentChunk
from ..models.document import Document
from ..agents.base import BaseAgent
from ..agents.summarizer import SummarizerAgent
from ..agents.quiz_generator import QuizGeneratorAgent
from ..agents.concept_mapper import ConceptMapperAgent

logger = logging.getLogger(__name__)

AGENT_REGISTRY: Dict[str, Type[BaseAgent]] = {
    "summarizer": SummarizerAgent,
    "concept_mapper": ConceptMapperAgent,
    "quiz_generator": QuizGeneratorAgent,
}

# Maximum number of agents that may be requested in a single analysis.
# Prevents unbounded DB inserts + LLM calls in one synchronous request.
_MAX_AGENTS_PER_REQUEST = 10

router = APIRouter()


class AnalysisRequest(BaseModel):
    document_id: uuid.UUID
    agents: List[str] = Field(
        default=["summarizer", "concept_mapper"],
        max_length=_MAX_AGENTS_PER_REQUEST,
    )
    target_audience: str = Field(default="general")
    # Maximum chunks fed to each agent. None = use service default (20).
    max_chunks: Optional[int] = Field(default=None, ge=1, le=500)


class AnalysisCreateResponse(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    status: str
    agents_requested: List[str]
    agents_executed: List[str] = Field(default_factory=list, description="Agents that completed successfully")
    skipped_agents: List[str] = Field(default_factory=list, description="Agent names that were unknown, had no data, or failed validation")
    failed_agents: List[str] = Field(default_factory=list, description="Agent names that failed during execution")
    chunks_available: int = Field(default=0, description="Total chunks available for the document")
    chunks_used: int = Field(default=0, description="Chunks actually fed to agents")
    model_config = ConfigDict(from_attributes=True)


class AnalysisOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    document_id: uuid.UUID
    status: str
    model: Optional[str] = None
    provider: Optional[str] = None
    agents_used: Optional[List[str]] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    created_at: str
    updated_at: str
    model_config = ConfigDict(from_attributes=True)


class AgentTurnOut(BaseModel):
    id: uuid.UUID
    analysis_id: uuid.UUID
    agent_name: str
    status: str
    role: Optional[str] = None
    response: Optional[str] = None
    tokens_used: Optional[int] = None
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


async def _publish_governance_event(
    tenant_id: uuid.UUID,
    event_type_str: str,
    ai_model: str,
    ai_provider: str,
    outcome: dict,
) -> None:
    try:
        bus = get_event_bus()
        await bus.publish(BaseEvent(
            event_type=EventType.AUDIT_EVENT_RECORDED,
            tenant_id=tenant_id,
            producer_service="analysis-engine",
            payload={
                "event_type": event_type_str,
                "ai_model": ai_model,
                "ai_provider": ai_provider,
                "outcome": outcome,
            },
        ))
    except Exception as exc:
        logger.error(
            "Failed to publish governance event: %s", exc, exc_info=True,
        )
        # TODO: increment a Prometheus counter here so silent compliance gaps
        # are surfaced in dashboards rather than buried in logs.


@router.post("/analyses", response_model=AnalysisCreateResponse, status_code=status.HTTP_201_CREATED, tags=["analyses"])
async def create_analysis(
    request: AnalysisRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Start a new analysis job for a document.

    - Verifies the document belongs to this tenant.
    - Calls validate_input() on each agent before run().
    - Unknown agents and validation failures are collected in skipped_agents.
    - Agent-level errors are caught per-agent so the transaction is never
      left open mid-loop; orphaned rows are avoided.
    - If any agent fails during execution, the analysis is marked 'partial'.
    - If all agents fail, the analysis is marked 'failed'.
    """
    agents_list = request.agents or ["summarizer"]
    max_chunks = request.max_chunks or int(os.getenv("DEFAULT_MAX_CHUNKS", "20"))

    # --- Tenant ownership check on document -----------------------------------
    doc_result = await db.execute(
        select(Document.id).where(
            Document.id == request.document_id,
            Document.tenant_id == tenant_id,
        )
    )
    if doc_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Document not found")

    analysis_id = uuid.uuid4()

    await db.execute(insert(Analysis).values(
        id=analysis_id,
        tenant_id=tenant_id,
        document_id=request.document_id,
        status="queued",
        agents_used=agents_list,
    ))
    await db.flush()

    total_input_tokens = 0
    skipped_agents: List[str] = []
    failed_agents: List[str] = []
    executed_agents: List[str] = []
    last_model = os.getenv("AI_MODEL", "llama3.2")
    last_provider = os.getenv("AI_PROVIDER", "ollama")

    # Fetch chunks once, scoped to this tenant's document.
    chunk_result = await db.execute(
        select(DocumentChunk)
        .where(
            DocumentChunk.document_id == request.document_id,
            DocumentChunk.tenant_id == tenant_id,
        )
        .order_by(DocumentChunk.chunk_index)
    )
    all_chunks = chunk_result.scalars().all()
    chunks_available = len(all_chunks)
    selected_chunks = all_chunks[:max_chunks]
    chunks_used = len(selected_chunks)

    if chunks_used < chunks_available:
        logger.info(
            "Analysis %s: using %d of %d available chunks (max_chunks=%d)",
            analysis_id, chunks_used, chunks_available, max_chunks,
        )

    chunk_ids = [c.id for c in selected_chunks]
    chunk_texts = [c.content for c in selected_chunks]

    for agent_name in agents_list:
        agent_cls = AGENT_REGISTRY.get(agent_name)
        if agent_cls is None:
            logger.warning("create_analysis: unknown agent '%s' for analysis %s — skipping", agent_name, analysis_id)
            skipped_agents.append(agent_name)
            continue

        agent_instance = agent_cls()

        turn_id = uuid.uuid4()
        await db.execute(insert(AgentTurn).values(
            id=turn_id, analysis_id=analysis_id, agent_name=agent_name,
            role=agent_name, prompt=f"Placeholder prompt for {agent_name}", status="running",
        ))
        await db.flush()

        if not all_chunks:
            logger.warning("No chunks found for document %s, skipping agent %s", request.document_id, agent_name)
            await db.execute(update(AgentTurn).where(AgentTurn.id == turn_id).values(status="skipped_no_data"))
            skipped_agents.append(agent_name)
            continue

        # validate_input errors are caught per-agent so the in-flight
        # transaction is not abandoned mid-loop, which would leave orphaned
        # Analysis/AgentTurn rows stuck in 'queued'/'running' forever.
        try:
            is_valid = await agent_instance.validate_input(request.document_id, chunk_ids, chunk_texts)
        except Exception as validation_exc:
            logger.error(
                "validate_input raised for agent '%s' analysis %s: %s",
                agent_name, analysis_id, validation_exc, exc_info=True,
            )
            await db.execute(
                update(AgentTurn).where(AgentTurn.id == turn_id).values(
                    status="failed",
                    error_message=f"Validation error: {validation_exc}",
                )
            )
            failed_agents.append(agent_name)
            continue

        if not is_valid:
            logger.warning("Agent '%s' rejected input for analysis %s — skipping", agent_name, analysis_id)
            await db.execute(update(AgentTurn).where(AgentTurn.id == turn_id).values(status="skipped_validation"))
            skipped_agents.append(agent_name)
            continue

        try:
            result = await agent_instance.run(
                request.document_id, chunk_ids, chunk_texts,
                {"tenant_id": tenant_id, "target_audience": request.target_audience},
            )
            tokens_used = result.get("tokens_used", 0)
            total_input_tokens += tokens_used
            if "model_used" in result:
                last_model = result["model_used"]
            if "provider" in result:
                last_provider = result["provider"]
            await db.execute(update(AgentTurn).where(AgentTurn.id == turn_id).values(
                status="completed", role=agent_instance.name,
                response=str(result), tokens_used=tokens_used,
            ))
            executed_agents.append(agent_name)

            await _publish_governance_event(
                tenant_id=tenant_id,
                event_type_str="ai_inference",
                ai_model=last_model,
                ai_provider=last_provider,
                outcome={"agent": agent_name, "analysis_id": str(analysis_id), "tokens": tokens_used},
            )
        except Exception as e:
            logger.error("Agent '%s' failed for analysis %s: %s", agent_name, analysis_id, e, exc_info=True)
            await db.execute(update(AgentTurn).where(AgentTurn.id == turn_id).values(
                status="failed", error_message=str(e),
            ))
            failed_agents.append(agent_name)

    completed_count = len(executed_agents)
    if completed_count == 0:
        final_status = "failed"
    elif failed_agents:
        final_status = "partial"
    else:
        final_status = "completed"

    error_msg = None
    if failed_agents:
        error_msg = f"Agents failed: {', '.join(failed_agents)}"

    await db.execute(update(Analysis).where(Analysis.id == analysis_id).values(
        status=final_status,
        model=last_model,
        provider=last_provider,
        # input_tokens = tokens consumed by prompts; output_tokens tracked
        # separately once agents return split counts (currently unavailable).
        input_tokens=total_input_tokens,
        output_tokens=None,
        # agents_used reflects what actually executed, not what was requested.
        agents_used=executed_agents,
        error_message=error_msg,
    ))
    await db.commit()

    return AnalysisCreateResponse(
        id=analysis_id,
        document_id=request.document_id,
        status=final_status,
        agents_requested=agents_list,
        agents_executed=executed_agents,
        skipped_agents=skipped_agents,
        failed_agents=failed_agents,
        chunks_available=chunks_available,
        chunks_used=chunks_used,
    )


@router.get("/analyses/{analysis_id}", response_model=AnalysisOut, tags=["analyses"])
async def get_analysis(
    analysis_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    result = await db.execute(
        select(Analysis).where(
            Analysis.id == analysis_id,
            Analysis.tenant_id == tenant_id,
        )
    )
    analysis = result.scalar_one_or_none()
    if not analysis:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return analysis


@router.get("/analyses/{analysis_id}/turns", response_model=List[AgentTurnOut], tags=["analyses"])
async def get_agent_turns(
    analysis_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    # Verify the analysis belongs to this tenant before exposing turn data.
    ownership = await db.execute(
        select(Analysis.id).where(
            Analysis.id == analysis_id,
            Analysis.tenant_id == tenant_id,
        )
    )
    if ownership.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Analysis not found")

    result = await db.execute(
        select(AgentTurn)
        .where(AgentTurn.analysis_id == analysis_id)
        .order_by(AgentTurn.created_at)
    )
    return result.scalars().all()

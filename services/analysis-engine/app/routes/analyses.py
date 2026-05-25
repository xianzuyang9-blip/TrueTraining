"""
Analysis Engine Routes - API Endpoints for Analysis Orchestration.

This module connects the Ingestion Service to the Curriculum Engine.
"""

import logging
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from ..models.analysis import Analysis
from ..models.agent_turn import AgentTurn
from ..agents.summarizer import SummarizerAgent
from ..agents.quiz_generator import QuizGeneratorAgent
from ..agents.concept_mapper import ConceptMapperAgent

logger = logging.getLogger(__name__)


async def get_tenant_db(tenant_id: uuid.UUID = Depends(get_tenant_id)) -> AsyncSession:
    """Get database session scoped to tenant."""
    async for session in get_db(tenant_id):
        yield session


router = APIRouter()

# =============================================================
# Pydantic Schemas
# =============================================================

class AnalysisRequest(BaseModel):
    document_id: uuid.UUID
    agents: List[str] = Field(
        default=["summarizer", "concept_mapper"],
        description="List of agent names to run",
    )
    target_audience: str = Field(default="general", description="Target audience for the analysis")

class AnalysisCreateResponse(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    status: str
    agents_requested: List[str]
    skipped_agents: List[str] = Field(
        default_factory=list,
        description="Agent names not recognised or that failed input validation",
    )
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
    model_config = ConfigDict(from_attributes=True)


# =============================================================
# Routes
# =============================================================

@router.post(
    "/analyses",
    response_model=AnalysisCreateResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["analyses"],
)
async def create_analysis(
    request: AnalysisRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Start a new analysis job for a document.

    1. Creates an Analysis record.
    2. Calls validate_input() on each agent before dispatch.
    3. Dispatches run() only on agents that pass validation.
    4. Returns with the analysis ID and any skipped agent names.
    """
    analysis_id = uuid.uuid4()
    agents_list = request.agents if request.agents else ["summarizer"]

    stmt = insert(Analysis).values(
        id=analysis_id,
        tenant_id=tenant_id,
        document_id=request.document_id,
        status="queued",
        agents_used=agents_list,
        model="placeholder-model-v1",
        provider="local",
    )
    await db.execute(stmt)
    await db.flush()

    agent_results: List[dict] = []
    total_tokens = 0
    skipped_agents: List[str] = []

    for agent_name in agents_list:
        agent_instance = None
        if agent_name == "summarizer":
            agent_instance = SummarizerAgent()
        elif agent_name == "concept_mapper":
            agent_instance = ConceptMapperAgent()
        elif agent_name == "quiz_generator":
            agent_instance = QuizGeneratorAgent()
        else:
            logger.warning(
                "create_analysis: unknown agent '%s' requested for analysis %s — skipping",
                agent_name,
                analysis_id,
            )
            skipped_agents.append(agent_name)
            continue

        turn_id = uuid.uuid4()
        prompt_text = f"Placeholder prompt for {agent_name} agent"
        turn_stmt = insert(AgentTurn).values(
            id=turn_id,
            analysis_id=analysis_id,
            agent_name=agent_name,
            role=agent_name,
            prompt=prompt_text,
            status="running",
        )
        await db.execute(turn_stmt)
        await db.flush()

        chunk_ids = [uuid.uuid4()]  # Placeholder — production: fetch real chunk_ids

        # fix (L5): validate_input() was defined as @abstractmethod on BaseAgent
        # but never called before run(). The contract is now enforced here.
        try:
            is_valid = await agent_instance.validate_input(request.document_id, chunk_ids)
        except Exception as validation_exc:
            logger.error(
                "create_analysis: validate_input raised for agent '%s' analysis %s: %s",
                agent_name,
                analysis_id,
                validation_exc,
                exc_info=True,
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Agent '{agent_name}' input validation error: {validation_exc}",
            )

        if not is_valid:
            logger.warning(
                "create_analysis: agent '%s' rejected input for analysis %s — skipping",
                agent_name,
                analysis_id,
            )
            await db.execute(
                update(AgentTurn)
                .where(AgentTurn.id == turn_id)
                .values(status="skipped_validation")
            )
            skipped_agents.append(agent_name)
            continue

        try:
            result = await agent_instance.run(
                request.document_id,
                chunk_ids,
                {
                    "tenant_id": tenant_id,
                    "target_audience": request.target_audience,
                },
            )
            tokens_used = result.get("tokens_used", 0)
            total_tokens += tokens_used
            await db.execute(
                update(AgentTurn)
                .where(AgentTurn.id == turn_id)
                .values(
                    status="completed",
                    role=agent_instance.name,
                    response=str(result),
                    tokens_used=tokens_used,
                )
            )
            agent_results.append(result)
        except Exception as e:
            await db.execute(
                update(AgentTurn)
                .where(AgentTurn.id == turn_id)
                .values(status="failed", error_message=str(e))
            )

    await db.execute(
        update(Analysis)
        .where(Analysis.id == analysis_id)
        .values(
            status="completed",
            input_tokens=total_tokens,
            output_tokens=total_tokens,
        )
    )
    await db.commit()

    return AnalysisCreateResponse(
        id=analysis_id,
        document_id=request.document_id,
        status="completed",
        agents_requested=agents_list,
        skipped_agents=skipped_agents,
    )


@router.get("/analyses/{analysis_id}", response_model=AnalysisOut, tags=["analyses"])
async def get_analysis(
    analysis_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get the status and results of an analysis."""
    result = await db.execute(select(Analysis).where(Analysis.id == analysis_id))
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
    """Get all agent turns for an analysis."""
    result = await db.execute(
        select(AgentTurn)
        .where(AgentTurn.analysis_id == analysis_id)
        .order_by(AgentTurn.created_at)
    )
    return result.scalars().all()

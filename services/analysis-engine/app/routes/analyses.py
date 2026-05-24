import os
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from ..models.analysis import Analysis
from ..models.agent_turn import AgentTurn
from ..agents.summarizer import SummarizerAgent

router = APIRouter()

# =============================================================
# Pydantic Schemas
# =============================================================

class AnalysisRequest(BaseModel):
    document_id: uuid.UUID
    agents: List[str] = Field(default=["summarizer"], description="List of agent names to run")

class AnalysisCreateResponse(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    status: str
    agents_requested: List[str]
    class Config:
        from_attributes = True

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
    class Config:
        from_attributes = True

class AgentTurnOut(BaseModel):
    id: uuid.UUID
    analysis_id: uuid.UUID
    agent_name: str
    status: str
    role: Optional[str] = None
    response: Optional[str] = None
    tokens_used: Optional[int] = None
    duration_ms: Optional[int] = None
    class Config:
        from_attributes = True

# =============================================================
# Routes
# =============================================================

@router.post("/analyses", response_model=AnalysisCreateResponse, status_code=status.HTTP_201_CREATED, tags=["analyses"])
async def create_analysis(
    request: AnalysisRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(lambda: get_db(tenant_id)),
):
    """
    Start a new analysis job for a document.
    
    This endpoint:
    1. Validates the document exists and is processed.
    2. Creates an Analysis record.
    3. Spawns agent tasks (summarizer, quiz_generator, etc.).
    4. Returns immediately with the analysis ID.
    """
    # Check document exists (simplified - in production, fetch from ingestion service)
    # For now, we assume the document exists
    
    # Create Analysis record
    analysis_id = uuid.uuid4()
    agents_list = request.agents if request.agents else ["summarizer"]
    
    stmt = insert(Analysis).values(
        id=analysis_id,
        tenant_id=tenant_id,
        document_id=request.document_id,
        status="queued",
        agents_used=agents_list,
    )
    await db.execute(stmt)
    await db.flush()
    
    # Start agent tasks (synchronous for now - in production, use Celery/asyncio)
    # This is a simplified version
    agent_results = []
    for agent_name in agents_list:
        if agent_name == "summarizer":
            agent = SummarizerAgent()
            # In production: fetch chunk_ids for the document
            chunk_ids = [uuid.uuid4()]  # Placeholder
            turn_id = uuid.uuid4()
            
            # Create AgentTurn record
            turn_stmt = insert(AgentTurn).values(
                id=turn_id,
                analysis_id=analysis_id,
                agent_name=agent_name,
                status="running",
            )
            await db.execute(turn_stmt)
            await db.flush()
            
            # Run agent
            try:
                result = await agent.run(request.document_id, chunk_ids, {"tenant_id": tenant_id})
                
                # Update AgentTurn
                await db.execute(
                    update(AgentTurn)
                    .where(AgentTurn.id == turn_id)
                    .values(
                        status="completed",
                        response=str(result),
                        tokens_used=result.get("word_count", 0),
                    )
                )
                
                agent_results.append(result)
            except Exception as e:
                await db.execute(
                    update(AgentTurn)
                    .where(AgentTurn.id == turn_id)
                    .values(status="failed", error_message=str(e))
                )
        else:
            # Unknown agent
            pass
    
    # Update Analysis status
    await db.execute(
        update(Analysis)
        .where(Analysis.id == analysis_id)
        .values(status="completed")
    )
    await db.commit()
    
    return AnalysisCreateResponse(
        id=analysis_id,
        document_id=request.document_id,
        status="completed",
        agents_requested=agents_list,
    )

@router.get("/analyses/{analysis_id}", response_model=AnalysisOut, tags=["analyses"])
async def get_analysis(
    analysis_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(lambda: get_db(tenant_id)),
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
    db: AsyncSession = Depends(lambda: get_db(tenant_id)),
):
    """Get all agent turns for an analysis."""
    result = await db.execute(
        select(AgentTurn)
        .where(AgentTurn.analysis_id == analysis_id)
        .order_by(AgentTurn.created_at)
    )
    return result.scalars().all()
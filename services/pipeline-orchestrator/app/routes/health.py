from fastapi import APIRouter
from pydantic import BaseModel
from typing import Dict, Optional
import os

from shared.health import build_health_payload

router = APIRouter()

class HealthResponse(BaseModel):
    status: str
    service: str
    checks: Optional[Dict[str, str]] = None

@router.get("/health", response_model=HealthResponse, tags=["health"])
async def health():
    payload = await build_health_payload(os.getenv("SERVICE_NAME", "pipeline-orchestrator"))
    return HealthResponse(**payload)

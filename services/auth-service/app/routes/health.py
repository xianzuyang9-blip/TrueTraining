from fastapi import APIRouter
from pydantic import BaseModel
from typing import Dict, Optional
import os

router = APIRouter()

class HealthResponse(BaseModel):
    status: str
    service: str

@router.get("/health", response_model=HealthResponse, tags=["health"])
async def health():
    return HealthResponse(status="ok", service=os.getenv("SERVICE_NAME", "auth-service"))

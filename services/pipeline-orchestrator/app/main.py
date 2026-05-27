"""
Pipeline Orchestrator - Main Application Entry Point.

The Pipeline Orchestrator coordinates the multi-stage training content generation
pipeline, managing agent workflows, provenance tracking, and artifact assembly.
"""

from __future__ import annotations
import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shared.lifespan import create_lifespan
from shared.middleware.tenant import TenantMiddleware
from shared.middleware.correlation import CorrelationIdMiddleware

from .routes import health_router, pipeline_router

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "pipeline-orchestrator"))

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app = FastAPI(
    title=f"True Training — {os.getenv('SERVICE_NAME', 'pipeline-orchestrator')}",
    version="0.1.0",
    lifespan=create_lifespan("pipeline-orchestrator"),
)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)

app.include_router(health_router)
app.include_router(pipeline_router)

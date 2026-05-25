"""
Pipeline Orchestrator - Main Application Entry Point.

The Pipeline Orchestrator coordinates the multi-stage training content generation
pipeline, managing agent workflows, provenance tracking, and artifact assembly.
"""

from __future__ import annotations
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from shared.middleware.tenant import TenantMiddleware

from .routes import health_router, pipeline_router
from .provenance import ProvenanceTracker

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "pipeline-orchestrator"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("%s starting up", os.getenv("SERVICE_NAME"))
    yield
    logger.info("%s shut down", os.getenv("SERVICE_NAME"))


app = FastAPI(
    title=f"True Training - {os.getenv('SERVICE_NAME', 'pipeline-orchestrator')}",
    version="0.1.0",
    lifespan=lifespan,
)

# Add tenant middleware
app.add_middleware(TenantMiddleware)

# Include routers
app.include_router(health_router)
app.include_router(pipeline_router)
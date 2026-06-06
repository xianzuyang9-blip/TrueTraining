"""
services/pipeline-orchestrator/main.py

Custom lifespan for pipeline-orchestrator that starts the PipelineWorker
after the shared lifespan (DB + Redis + EventBus) has initialised.

Pattern is identical to governance-service/main.py which uses the same
technique to boot AuditConsumer alongside the shared infrastructure.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shared.lifespan import create_lifespan
from shared.middleware.tenant import TenantMiddleware
from shared.middleware.correlation import CorrelationIdMiddleware

from app.routes import health_router, pipeline_router
from app.consumers import PipelineWorker

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "pipeline-orchestrator"))

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]


@asynccontextmanager
async def pipeline_lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Boot the shared infrastructure first, then start the pipeline worker.

    The worker must start AFTER create_lifespan completes because it needs:
      - app.state.event_bus (set by shared lifespan)
      - _db_session_module._session_factory (set by init_db in shared lifespan)
    """
    shared_lifespan = create_lifespan("pipeline-orchestrator")
    async with shared_lifespan(app):
        bus = getattr(app.state, "event_bus", None)
        worker = PipelineWorker(bus) if bus else None
        if worker:
            await worker.start()
        else:
            logger.warning(
                "pipeline-orchestrator: event_bus not available on app.state — "
                "PipelineWorker will NOT start. Check Redis connectivity."
            )
        try:
            yield
        finally:
            if worker:
                await worker.stop()


app = FastAPI(
    title=f"True Training — {os.getenv('SERVICE_NAME', 'pipeline-orchestrator')}",
    version="0.1.0",
    lifespan=pipeline_lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)

app.include_router(health_router)
app.include_router(pipeline_router)

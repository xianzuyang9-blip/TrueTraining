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
from app.consumers.audit_consumer import AuditConsumer
from app.routes.health import router as health_router
from app.routes.audit_events import router as audit_events_router

_log_level = os.getenv("LOG_LEVEL", "INFO")
logging.basicConfig(level=logging.getLevelName(_log_level), format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(os.getenv("SERVICE_NAME", "governance-service"))

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]


@asynccontextmanager
async def governance_lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    shared_lifespan = create_lifespan("governance-service")
    async with shared_lifespan(app):
        bus = getattr(app.state, "event_bus", None)
        consumer = AuditConsumer(bus) if bus else None
        if consumer:
            await consumer.start()
        try:
            yield
        finally:
            if consumer:
                await consumer.stop()


app = FastAPI(
    title=f"True Training — {os.getenv('SERVICE_NAME', 'service')}",
    version="0.1.0",
    lifespan=governance_lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)

app.include_router(health_router)
app.include_router(audit_events_router, prefix="/audit", tags=["audit"])

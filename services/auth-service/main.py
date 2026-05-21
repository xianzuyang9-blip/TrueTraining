"""
auth-service/main.py

Identity, JWT issuance, and tenant resolution.
ADR-005: multi-tenancy from initialization — every token carries tenant_id.

Endpoints:
    POST /auth/register
    POST /auth/login
    POST /auth/refresh
    GET  /auth/me
    GET  /health
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routes.auth import router as auth_router
from app.routes.health import router as health_router
from shared.db.session import init_db
from shared.events.bus import init_event_bus

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("auth-service")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("auth-service starting up")
    init_db(os.environ["DATABASE_URL"])
    bus = init_event_bus(os.environ["REDIS_URL"]) if os.getenv("REDIS_URL") else None
    if bus:
        await bus.connect()
    yield
    # Shutdown
    if bus:
        await bus.disconnect()
    logger.info("auth-service shut down")


app = FastAPI(
    title="True Training — Auth Service",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Tighten per-environment in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(auth_router, prefix="/auth", tags=["auth"])

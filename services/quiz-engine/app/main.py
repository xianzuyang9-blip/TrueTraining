"""
Quiz Engine Service - Main Application Entry Point.

The Quiz Engine generates assessments aligned with curriculum modules
and learning objectives.
"""

from __future__ import annotations
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes.health import router as health_router
from .routes.quizzes import router as quizzes_router
from shared.db.session import init_db
from shared.events.bus import init_event_bus
from shared.middleware.tenant import TenantMiddleware
from shared.middleware.correlation import CorrelationIdMiddleware

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "quiz-engine"))

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("%s starting up", os.getenv("SERVICE_NAME"))
    if os.getenv("DATABASE_URL"):
        init_db(os.environ["DATABASE_URL"])
    bus = None
    if os.getenv("REDIS_URL"):
        bus = init_event_bus(os.environ["REDIS_URL"])
        await bus.connect()
    yield
    if bus:
        await bus.disconnect()
    logger.info("%s shut down", os.getenv("SERVICE_NAME"))

app = FastAPI(
    title=f"True Training — {os.getenv('SERVICE_NAME', 'quiz-engine')}",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router)
app.include_router(quizzes_router)
from __future__ import annotations
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.routes.health import router as health_router
from app.routes.audit_events import router as audit_events_router
from shared.db.session import init_db
from shared.events.bus import init_event_bus
from shared.middleware.tenant import TenantMiddleware

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "service"))

# Trusted CORS origins — set CORS_ALLOWED_ORIGINS as comma-separated list in env.
_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]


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
    title=f"True Training — {os.getenv('SERVICE_NAME', 'service')}",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,  # fix: was ["*"] — invalid with allow_credentials=True
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(TenantMiddleware)
app.include_router(health_router)
app.include_router(audit_events_router, prefix="/api/v1")

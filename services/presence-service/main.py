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
from app.routes import health_router, presence_router

_log_level = os.getenv("LOG_LEVEL", "INFO")
logging.basicConfig(level=logging.getLevelName(_log_level), format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(os.getenv("SERVICE_NAME", "presence-service"))

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]


@asynccontextmanager
async def presence_lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    shared_lifespan = create_lifespan("presence-service")
    async with shared_lifespan(app):
        yield


app = FastAPI(
    title=f"True Training — {os.getenv('SERVICE_NAME', 'service')}",
    version="0.1.0",
    lifespan=presence_lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)

app.include_router(health_router)
app.include_router(presence_router)

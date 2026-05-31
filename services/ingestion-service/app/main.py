"""FastAPI entrypoint for the ingestion service.

The original top-level ``services/ingestion-service/main.py`` file is now a thin
wrapper that simply imports this module for backwards compatibility. The tests
expect ``from app.main import app`` to resolve, so we expose the FastAPI instance
here under the ``app`` name.
"""

from __future__ import annotations
import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes.health import router as health_router
from .routes.documents import router as documents_router
from shared.lifespan import create_lifespan
from shared.middleware.tenant import TenantMiddleware
from shared.middleware.correlation import CorrelationIdMiddleware

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "service"))

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app = FastAPI(
    title=f"True Training — {os.getenv('SERVICE_NAME', 'service')}",
    version="0.1.0",
    lifespan=create_lifespan("ingestion-service"),
)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router)
app.include_router(documents_router)

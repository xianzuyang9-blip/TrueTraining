"""
auth-service/main.py

Identity, JWT issuance, and tenant resolution.
ADR-005: multi-tenancy from initialization — every token carries tenant_id.

Endpoints:
POST /auth/register
POST /auth/login
POST /auth/refresh
GET /auth/me
GET /health
"""

from __future__ import annotations

import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routes.auth import router as auth_router
from app.routes.health import router as health_router
from shared.lifespan import create_lifespan
from shared.middleware.tenant import TenantMiddleware
from shared.middleware.correlation import CorrelationIdMiddleware

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("auth-service")

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app = FastAPI(
    title="True Training — Auth Service",
    version="0.1.0",
    lifespan=create_lifespan("auth-service"),
    docs_url="/docs",
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(TenantMiddleware, require_tenant=False)
app.add_middleware(CorrelationIdMiddleware)

app.include_router(health_router)
app.include_router(auth_router, prefix="/auth", tags=["auth"])

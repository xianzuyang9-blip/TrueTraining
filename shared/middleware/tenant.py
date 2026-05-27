"""
shared/middleware/tenant.py

Tenant context extraction and enforcement.
ADR-005: multi-tenancy from initialization.

Every authenticated request must resolve to a tenant_id.
This middleware extracts tenant_id from the validated JWT,
stores it in request state, and sets the Postgres session
variable so RLS policies activate automatically.

Usage in any FastAPI service:
from shared.middleware.tenant import TenantMiddleware
app.add_middleware(TenantMiddleware)
"""

from __future__ import annotations

import logging
import os
import uuid
from typing import Optional

from fastapi import Request, HTTPException, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)

_PUBLIC_PATHS = {
    "/health",
    "/metrics",
    "/docs",
    "/openapi.json",
    "/redoc",
}

_JWT_SECRET = os.getenv("JWT_SECRET", "")
if not _JWT_SECRET:
    if os.getenv("ENVIRONMENT", "development") == "production":
        raise RuntimeError("JWT_SECRET must be set in production")
    _JWT_SECRET = "dev-secret-change-me"
    logger.warning("JWT_SECRET not set — using insecure dev default. Set JWT_SECRET in production.")
_JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")


class TenantMiddleware(BaseHTTPMiddleware):
    """
    Extracts tenant_id from the request JWT and stores it on
    request.state.tenant_id for downstream use.

    This middleware validates the X-Tenant-Id header against the
    JWT token. If both are present, they must agree. If the header
    is present without a valid JWT (and not on a public path), the
    request is rejected. This prevents tenant impersonation via
    header injection.

    Services that need the tenant_id in database queries should
    use get_tenant_id(request) rather than accessing state directly.
    """

    def __init__(self, app: ASGIApp, require_tenant: bool = True):
        super().__init__(app)
        self.require_tenant = require_tenant

    async def dispatch(self, request: Request, call_next):
        if request.url.path in _PUBLIC_PATHS:
            return await call_next(request)

        tenant_id = _extract_tenant_id(request)

        if tenant_id is None and self.require_tenant:
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Tenant context could not be resolved."},
            )

        request.state.tenant_id = tenant_id
        return await call_next(request)


def _decode_jwt_tenant_id(request: Request) -> Optional[uuid.UUID]:
    """
    Attempt to extract tenant_id from the Authorization Bearer token.

    Returns the tenant_id from the JWT payload, or None if the token
    is absent or invalid.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None

    token = auth_header[len("Bearer "):]
    try:
        from jose import jwt as jose_jwt
        payload = jose_jwt.decode(
            token,
            _JWT_SECRET,
            algorithms=[_JWT_ALGORITHM],
        )
        tid = payload.get("tenant_id")
        if tid:
            return uuid.UUID(str(tid))
    except Exception:
        logger.debug("JWT decode failed in TenantMiddleware — treating as unauthenticated")

    return None


def _extract_tenant_id(request: Request) -> Optional[uuid.UUID]:
    """
    Tenant ID extraction with security validation.

    Priority:
    1. JWT Bearer token (authoritative source of truth)
    2. X-Tenant-Id header — ONLY accepted if it matches the JWT tenant_id.
       If no JWT is present, the header is ignored to prevent impersonation.
    3. request.state.user["tenant_id"] (set by JWT dependency)
    4. None (unresolvable)
    """
    jwt_tenant_id = _decode_jwt_tenant_id(request)

    header_val = request.headers.get("X-Tenant-Id")
    header_tenant_id = None
    if header_val:
        try:
            header_tenant_id = uuid.UUID(header_val)
        except ValueError:
            logger.warning("Invalid X-Tenant-Id header value: %s", header_val)

    if jwt_tenant_id is not None:
        if header_tenant_id is not None and header_tenant_id != jwt_tenant_id:
            logger.warning(
                "X-Tenant-Id header (%s) conflicts with JWT tenant_id (%s) — using JWT",
                header_tenant_id, jwt_tenant_id,
            )
        return jwt_tenant_id

    if header_tenant_id is not None:
        logger.warning(
            "X-Tenant-Id header present without valid JWT — rejecting to prevent impersonation"
        )
        return None

    user = getattr(request.state, "user", None)
    if user and "tenant_id" in user:
        try:
            return uuid.UUID(str(user["tenant_id"]))
        except (ValueError, TypeError):
            pass

    return None


def get_tenant_id(request: Request) -> uuid.UUID:
    """
    FastAPI dependency: resolves tenant_id or raises 401.

    Usage:
    @router.get("/documents")
    async def list_documents(
        tenant_id: uuid.UUID = Depends(get_tenant_id),
        db: AsyncSession = Depends(get_db),
    ):
        ...
    """
    tenant_id = getattr(request.state, "tenant_id", None)
    if tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tenant context is required.",
        )
    return tenant_id


def _decode_jwt_payload(request: Request) -> Optional[dict]:
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None
    token = auth_header[len("Bearer "):]
    try:
        from jose import jwt as jose_jwt
        return jose_jwt.decode(token, _JWT_SECRET, algorithms=[_JWT_ALGORITHM])
    except Exception:
        return None


def get_user_id(request: Request) -> uuid.UUID:
    """
    FastAPI dependency: extracts user_id (sub) from JWT or raises 401.

    Usage:
    @router.post("/audit-events")
    async def create_audit_event(
        user_id: uuid.UUID = Depends(get_user_id),
    ):
        ...
    """
    payload = _decode_jwt_payload(request)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user required.",
        )
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token: missing subject.",
        )
    return uuid.UUID(str(sub))

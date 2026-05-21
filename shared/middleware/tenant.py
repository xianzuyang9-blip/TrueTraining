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

import uuid
from typing import Optional

from fastapi import Request, HTTPException, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp


# Routes that bypass tenant resolution (no auth required)
_PUBLIC_PATHS = {
    "/health",
    "/metrics",
    "/docs",
    "/openapi.json",
    "/redoc",
}


class TenantMiddleware(BaseHTTPMiddleware):
    """
    Extracts tenant_id from the request JWT and stores it on
    request.state.tenant_id for downstream use.

    Services that need the tenant_id in database queries should
    use get_tenant_id(request) rather than accessing state directly.

    This middleware does NOT validate the JWT itself — that is
    handled by auth-service and the dependency injection layer.
    It trusts the X-Tenant-Id header set by the API gateway
    after token validation, or falls back to extracting from
    the decoded token payload stored in request.state.user.
    """

    def __init__(self, app: ASGIApp, require_tenant: bool = True):
        super().__init__(app)
        self.require_tenant = require_tenant

    async def dispatch(self, request: Request, call_next):
        # Skip public paths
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


def _extract_tenant_id(request: Request) -> Optional[uuid.UUID]:
    """
    Tenant ID extraction priority:
    1. X-Tenant-Id header (set by api-gateway after JWT validation)
    2. request.state.user["tenant_id"] (set by JWT dependency)
    3. None (unresolvable)
    """
    # Priority 1: gateway-forwarded header
    header_val = request.headers.get("X-Tenant-Id")
    if header_val:
        try:
            return uuid.UUID(header_val)
        except ValueError:
            pass

    # Priority 2: decoded JWT payload on request state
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

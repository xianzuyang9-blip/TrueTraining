"""
shared/middleware/tenant.py

Tenant context extraction middleware (ADR-005).

Extracts the tenant_id claim from the Bearer JWT on every incoming request
and stores it on ``request.state.tenant_id``. Services can read that value
from any dependency or route handler without touching the token again.

Fixes applied:
FIX(high)  T-1: get_tenant_id and get_user_id now catch ValueError when the
  JWT claim is not a valid UUID and raise HTTP 401 instead of letting a raw
  500 propagate to the client.
FIX(low)   T-2: HTTPException / status imports hoisted to module level.
  Previously they were re-imported inside the function body on every hot-path
  call — a deferred-import pattern that adds unnecessary overhead at request
  time in a high-frequency dependency.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import HTTPException, status
from fastapi import Depends  # noqa: F401 — re-exported for consumers
from jose import JWTError, jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from shared.config import JWT_ALGORITHM, JWT_SECRET

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Single JWT decode helper
# ---------------------------------------------------------------------------

def _decode_jwt(authorization: Optional[str]) -> Optional[dict]:
    """
    Decode a Bearer JWT from an Authorization header value.

    Returns the decoded payload dict on success, or None when:
    - The header is absent / not a Bearer token.
    - The token is invalid or expired.

    Errors are logged at DEBUG level only — the middleware does not reject
    the request here; that is the responsibility of the individual service's
    auth dependency.
    """
    if not authorization:
        return None

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None

    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError as exc:
        logger.debug("TenantMiddleware: JWT decode failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# FastAPI dependency helpers
# ---------------------------------------------------------------------------

def get_tenant_id(request: Request) -> uuid.UUID:
    """FastAPI dependency: return the tenant_id from the decoded JWT payload."""
    tid = getattr(request.state, "tenant_id", None)
    if tid is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid tenant context.",
        )
    # FIX(high) T-1: catch ValueError so a malformed UUID claim produces a
    # clean 401 rather than an unhandled 500.
    try:
        return uuid.UUID(str(tid))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tenant_id claim in token.",
        )


def get_user_id(request: Request) -> uuid.UUID:
    """FastAPI dependency: return the user sub claim from the decoded JWT payload."""
    payload = getattr(request.state, "jwt_payload", None)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication.",
        )
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing subject claim.",
        )
    # FIX(high) T-1: same guard for the sub claim.
    try:
        return uuid.UUID(str(sub))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid subject claim in token.",
        )


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------

class TenantMiddleware(BaseHTTPMiddleware):
    """
    Starlette middleware that extracts tenant_id from the JWT on every
    request and stores it on request.state.tenant_id.

    Uses _decode_jwt exactly once per request — the result is cached on
    request.state so downstream auth dependencies can read the payload
    from state rather than decoding again.
    """

    def __init__(self, app, require_tenant: bool = True):
        super().__init__(app)
        self.require_tenant = require_tenant

    async def dispatch(self, request: Request, call_next) -> Response:
        authorization: Optional[str] = request.headers.get("Authorization")

        payload = _decode_jwt(authorization)

        if payload is not None:
            request.state.tenant_id = payload.get("tenant_id")
            request.state.jwt_payload = payload
        else:
            request.state.tenant_id = None
            request.state.jwt_payload = None

        return await call_next(request)

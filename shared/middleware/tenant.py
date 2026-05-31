"""
shared/middleware/tenant.py

Tenant context extraction middleware (ADR-005).

Extracts the tenant_id claim from the Bearer JWT on every incoming request
and stores it on ``request.state.tenant_id``. Services can read that value
from any dependency or route handler without touching the token again.

Fixes applied (see inline comments):
FIX(medium): Collapsed _decode_jwt_tenant_id and _decode_jwt_payload into a
  single private helper (_decode_jwt) so there is exactly ONE decode path in
  the codebase. Previously the middleware decoded independently from the
  auth dependency, doubling the decode cost per request and creating two
  divergent paths that could drift if one was updated without the other.

FIX(low): The two near-duplicate private functions (_decode_jwt_tenant_id
  and _decode_jwt_payload) have been replaced by the single _decode_jwt
  helper below.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import Depends
from jose import JWTError, jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from shared.config import JWT_ALGORITHM, JWT_SECRET

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# FIX: single JWT decode helper — replaces the two near-duplicate functions
# (_decode_jwt_tenant_id and _decode_jwt_payload) that previously existed.
# Both did identical Bearer extraction + jose_jwt.decode().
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
# FastAPI dependency helpers — read pre-decoded claims from request.state
# ---------------------------------------------------------------------------

def get_tenant_id(request: Request) -> uuid.UUID:
    """FastAPI dependency: return the tenant_id from the decoded JWT payload."""
    tid = getattr(request.state, "tenant_id", None)
    if tid is None:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid tenant context.",
        )
    return uuid.UUID(str(tid))


def get_user_id(request: Request) -> uuid.UUID:
    """FastAPI dependency: return the user sub claim from the decoded JWT payload."""
    payload = getattr(request.state, "jwt_payload", None)
    if payload is None:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication.",
        )
    sub = payload.get("sub")
    if not sub:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing subject claim.",
        )
    return uuid.UUID(str(sub))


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

    async def dispatch(self, request: Request, call_next) -> Response:
        authorization: Optional[str] = request.headers.get("Authorization")

        # Single decode — result stored on state for downstream consumers.
        payload = _decode_jwt(authorization)

        if payload is not None:
            request.state.tenant_id = payload.get("tenant_id")
            # Cache the full payload so auth dependencies can access other
            # claims (sub, email, jti, exp) without a second decode.
            request.state.jwt_payload = payload
        else:
            request.state.tenant_id = None
            request.state.jwt_payload = None

        return await call_next(request)

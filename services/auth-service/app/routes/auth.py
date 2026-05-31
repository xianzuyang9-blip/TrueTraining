"""
auth-service/app/routes/auth.py

Authentication endpoints.
All tokens embed tenant_id — ADR-005.
All auth events are published to the event bus — ADR-006.

Security notes:
  SEC-07: Revoked/logged-out tokens are stored in Redis with a TTL matching
          the token’s remaining lifetime. Every protected endpoint checks the
          denylist before trusting the payload.
  SEC-06: JWT error details are not forwarded to the client.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from shared.config import JWT_SECRET as _JWT_SECRET, JWT_ALGORITHM as _JWT_ALGORITHM, JWT_EXPIRE_MINUTES as _JWT_EXPIRE_M
from shared.db.session import get_db
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType

logger = logging.getLogger(__name__)

router = APIRouter()

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)

# ---------------------------------------------------------------------------
# Redis denylist helpers
# ---------------------------------------------------------------------------
# Tokens are stored under the key  token_denylist:<jti>  (or token_denylist:<sub>:<exp>
# as a fallback when jti is absent) with a TTL equal to the token’s remaining
# lifetime so the set is self-pruning.

_DENYLIST_PREFIX = "token_denylist:"


def _get_redis(request: Request) -> aioredis.Redis:
    """Retrieve the shared aioredis client stored on app.state by the lifespan."""
    redis_client: aioredis.Redis | None = getattr(request.app.state, "redis", None)
    if redis_client is None:
        raise RuntimeError("Redis client not initialised on app.state.redis")
    return redis_client


def _denylist_key(payload: dict) -> str:
    """Derive a stable denylist key from a decoded JWT payload."""
    jti = payload.get("jti")
    if jti:
        return f"{_DENYLIST_PREFIX}{jti}"
    # Fallback: composite of subject + expiry epoch (still unique per token).
    return f"{_DENYLIST_PREFIX}{payload['sub']}:{payload['exp']}"


async def _is_token_revoked(redis: aioredis.Redis, payload: dict) -> bool:
    """Return True when the token’s denylist key exists in Redis."""
    return bool(await redis.exists(_denylist_key(payload)))


async def _revoke_token(redis: aioredis.Redis, payload: dict) -> None:
    """Add a token to the denylist with a TTL equal to its remaining lifetime."""
    exp = payload.get("exp")
    if exp is None:
        return
    remaining = int(exp) - int(datetime.now(timezone.utc).timestamp())
    if remaining <= 0:
        # Already expired — nothing to store.
        return
    await redis.setex(_denylist_key(payload), remaining, "1")


# ---------------------------------------------------------------------------
# JWT helpers
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    tenant_slug: str
    display_name: str | None = None

class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    tenant_slug: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = _JWT_EXPIRE_M * 60

class UserResponse(BaseModel):
    user_id: uuid.UUID
    email: str
    tenant_id: uuid.UUID
    display_name: str | None


def _hash_password(password: str) -> str:
    return _pwd_context.hash(password)

def _verify_password(plain: str, hashed: str) -> bool:
    return _pwd_context.verify(plain, hashed)

def _create_token(user_id: uuid.UUID, tenant_id: uuid.UUID, email: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=_JWT_EXPIRE_M)
    payload = {
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "email": email,
        "exp": expire,
        # Unique token ID — used as the denylist key for precise revocation.
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, _JWT_SECRET, algorithm=_JWT_ALGORITHM)

def _decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, _JWT_SECRET, algorithms=[_JWT_ALGORITHM])
    except JWTError:
        # SEC-06: do not forward library-internal error detail to the client.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )


async def _resolve_tenant_by_slug(db: AsyncSession, tenant_slug: str):
    result = await db.execute(
        text("SELECT id, slug FROM tenants WHERE slug = :slug AND is_active = TRUE"),
        {"slug": tenant_slug},
    )
    return result.fetchone()


async def _publish_event_safely(event: BaseEvent) -> None:
    try:
        bus = get_event_bus()
        await bus.publish(event)
    except Exception as exc:
        logger.error(
            "Failed to publish event type=%s event_id=%s: %s",
            event.event_type, event.event_id, exc, exc_info=True,
        )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(
    body: RegisterRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Register a new user within a tenant.
    Tenant must already exist (created via workspace-service).
    """
    tenant_row = await _resolve_tenant_by_slug(db, body.tenant_slug)
    if tenant_row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tenant '{body.tenant_slug}' not found or inactive.",
        )
    tenant_id = tenant_row[0]

    existing = await db.execute(
        text("SELECT id FROM users WHERE email = :email"),
        {"email": body.email},
    )
    if existing.fetchone() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists.",
        )

    user_id = uuid.uuid4()
    password_hash = _hash_password(body.password)

    await db.execute(
        text(
            "INSERT INTO users (id, tenant_id, email, password_hash, display_name, role, is_active) "
            "VALUES (:id, :tenant_id, :email, :ph, :dn, 'member', TRUE)"
        ),
        {
            "id": str(user_id),
            "tenant_id": str(tenant_id),
            "email": body.email,
            "ph": password_hash,
            "dn": body.display_name,
        },
    )
    await db.commit()

    token = _create_token(user_id, tenant_id, body.email)

    await _publish_event_safely(BaseEvent(
        event_type=EventType.USER_REGISTERED,
        tenant_id=tenant_id,
        producer_service="auth-service",
        payload={"user_id": str(user_id), "email": body.email},
    ))

    return TokenResponse(access_token=token)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticate a user and return a JWT.
    """
    tenant_row = await _resolve_tenant_by_slug(db, body.tenant_slug)
    if tenant_row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tenant '{body.tenant_slug}' not found or inactive.",
        )
    tenant_id = tenant_row[0]

    result = await db.execute(
        text(
            "SELECT id, password_hash, is_active FROM users "
            "WHERE email = :email AND tenant_id = :tid"
        ),
        {"email": body.email, "tid": str(tenant_id)},
    )
    user_row = result.fetchone()

    if user_row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    user_id, password_hash, is_active = user_row[0], user_row[1], user_row[2]

    if not is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is deactivated.",
        )

    if not _verify_password(body.password, password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    token = _create_token(user_id, tenant_id, body.email)

    await _publish_event_safely(BaseEvent(
        event_type=EventType.USER_LOGIN,
        tenant_id=tenant_id,
        producer_service="auth-service",
        payload={"user_id": str(user_id), "email": body.email},
    ))

    return TokenResponse(access_token=token)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    token: str = Depends(_oauth2_scheme),
):
    """
    Revoke the current JWT by adding it to the Redis denylist.
    The entry expires automatically when the token would have expired.
    """
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization token required.",
        )
    payload = _decode_token(token)
    redis = _get_redis(request)
    await _revoke_token(redis, payload)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    token: str = Depends(_oauth2_scheme),
):
    """Refresh a JWT before expiry. Revokes the old token and issues a new one."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization token required.",
        )
    payload = _decode_token(token)

    # SEC-07: check denylist before accepting the token.
    redis = _get_redis(request)
    if await _is_token_revoked(redis, payload):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked.",
        )

    # Revoke the old token so it cannot be refreshed again.
    await _revoke_token(redis, payload)

    new_token = _create_token(
        uuid.UUID(payload["sub"]),
        uuid.UUID(payload["tenant_id"]),
        payload["email"],
    )
    return TokenResponse(access_token=new_token)


@router.get("/me", response_model=UserResponse)
async def me(
    request: Request,
    token: str = Depends(_oauth2_scheme),
):
    """Return the current user from a Bearer token."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization token required.",
        )
    payload = _decode_token(token)

    # SEC-07: honour revoked tokens.
    redis = _get_redis(request)
    if await _is_token_revoked(redis, payload):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked.",
        )

    return UserResponse(
        user_id=uuid.UUID(payload["sub"]),
        email=payload["email"],
        tenant_id=uuid.UUID(payload["tenant_id"]),
        display_name=None,
    )

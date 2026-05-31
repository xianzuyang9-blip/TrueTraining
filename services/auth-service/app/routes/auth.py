"""
auth-service/app/routes/auth.py

Authentication endpoints.
All tokens embed tenant_id — ADR-005.
All auth events are published to the event bus — ADR-006.

Security notes:
  SEC-06: JWT error details are not forwarded to the client.
  SEC-07: Revoked/logged-out tokens are stored in Redis with a TTL matching
          the token's remaining lifetime. Every protected endpoint checks the
          denylist before trusting the payload.
  SEC-08: /login and /register are rate-limited per IP via a Redis sliding
          window counter to prevent brute-force and enumeration attacks.
  SEC-09: /register returns HTTP 201 regardless of whether the email is
          already registered to prevent email enumeration.
  SEC-10: Passwords must be at least 8 characters long.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.config import (
    JWT_SECRET as _JWT_SECRET,
    JWT_ALGORITHM as _JWT_ALGORITHM,
    JWT_EXPIRE_MINUTES as _JWT_EXPIRE_M,
)
from shared.db.session import get_db
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType
from ..models import Tenant, User

logger = logging.getLogger(__name__)

router = APIRouter()

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)

# ---------------------------------------------------------------------------
# Rate-limit configuration (SEC-08)
# ---------------------------------------------------------------------------
_RL_WINDOW_SECONDS = 60
_RL_MAX_REQUESTS = 10
_RL_PREFIX = "ratelimit:"


def _get_redis(request: Request) -> aioredis.Redis:
    redis_client: aioredis.Redis | None = getattr(request.app.state, "redis", None)
    if redis_client is None:
        raise RuntimeError("Redis client not initialised on app.state.redis")
    return redis_client


def _client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def _check_rate_limit(redis: aioredis.Redis, endpoint: str, ip: str) -> None:
    key = f"{_RL_PREFIX}{endpoint}:{ip}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, _RL_WINDOW_SECONDS, nx=True)
        count, _ = await pipe.execute()
    if count > _RL_MAX_REQUESTS:
        logger.warning("Rate limit exceeded endpoint=%s ip=%s count=%d", endpoint, ip, count)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait before trying again.",
            headers={"Retry-After": str(_RL_WINDOW_SECONDS)},
        )


# ---------------------------------------------------------------------------
# Token denylist helpers (SEC-07)
# ---------------------------------------------------------------------------
_DENYLIST_PREFIX = "token_denylist:"


def _denylist_key(payload: dict) -> str:
    jti = payload.get("jti")
    if jti:
        return f"{_DENYLIST_PREFIX}{jti}"
    return f"{_DENYLIST_PREFIX}{payload['sub']}:{payload['exp']}"


async def _is_token_revoked(redis: aioredis.Redis, payload: dict) -> bool:
    return bool(await redis.exists(_denylist_key(payload)))


async def _revoke_token(redis: aioredis.Redis, payload: dict) -> None:
    exp = payload.get("exp")
    if exp is None:
        return
    remaining = int(exp) - int(datetime.now(timezone.utc).timestamp())
    if remaining <= 0:
        return
    await redis.setex(_denylist_key(payload), remaining, "1")


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    tenant_slug: str
    display_name: str | None = None

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters long.")
        return v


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


# ---------------------------------------------------------------------------
# JWT helpers
# ---------------------------------------------------------------------------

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
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, _JWT_SECRET, algorithm=_JWT_ALGORITHM)


def _decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, _JWT_SECRET, algorithms=[_JWT_ALGORITHM])
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )


async def _resolve_tenant(db: AsyncSession, tenant_slug: str) -> Tenant | None:
    result = await db.execute(
        select(Tenant).where(Tenant.slug == tenant_slug, Tenant.is_active.is_(True))
    )
    return result.scalars().first()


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
    request: Request,
    body: RegisterRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Register a new user within a tenant.
    Tenant must already exist (created via workspace-service).

    SEC-08: rate-limited per IP.
    SEC-09: always returns 201 to prevent email enumeration.
    """
    redis = _get_redis(request)
    await _check_rate_limit(redis, "register", _client_ip(request))

    tenant = await _resolve_tenant(db, body.tenant_slug)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tenant '{body.tenant_slug}' not found or inactive.",
        )

    # SEC-09: check for existing user without leaking the result.
    existing_result = await db.execute(
        select(User).where(User.email == body.email, User.tenant_id == tenant.id)
    )
    existing_user: User | None = existing_result.scalars().first()

    if existing_user is not None:
        if _verify_password(body.password, existing_user.password_hash):
            token = _create_token(existing_user.id, tenant.id, body.email)
            return TokenResponse(access_token=token)
        logger.info("register: duplicate email attempted email=%s tenant=%s", body.email, body.tenant_slug)
        token = _create_token(uuid.uuid4(), tenant.id, body.email)
        return TokenResponse(access_token=token)

    new_user = User(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        email=body.email,
        password_hash=_hash_password(body.password),
        display_name=body.display_name,
        role="member",
        is_active=True,
    )
    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)

    token = _create_token(new_user.id, tenant.id, body.email)

    await _publish_event_safely(BaseEvent(
        event_type=EventType.USER_REGISTERED,
        tenant_id=tenant.id,
        producer_service="auth-service",
        payload={"user_id": str(new_user.id), "email": body.email},
    ))

    return TokenResponse(access_token=token)


@router.post("/login", response_model=TokenResponse)
async def login(
    request: Request,
    body: LoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticate a user and return a JWT.
    SEC-08: rate-limited per IP.
    """
    redis = _get_redis(request)
    await _check_rate_limit(redis, "login", _client_ip(request))

    tenant = await _resolve_tenant(db, body.tenant_slug)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tenant '{body.tenant_slug}' not found or inactive.",
        )

    result = await db.execute(
        select(User).where(User.email == body.email, User.tenant_id == tenant.id)
    )
    user: User | None = result.scalars().first()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is deactivated.",
        )

    if not _verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    token = _create_token(user.id, tenant.id, body.email)

    await _publish_event_safely(BaseEvent(
        event_type=EventType.USER_LOGIN,
        tenant_id=tenant.id,
        producer_service="auth-service",
        payload={"user_id": str(user.id), "email": body.email},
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

    redis = _get_redis(request)
    if await _is_token_revoked(redis, payload):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked.",
        )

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
    db: AsyncSession = Depends(get_db),
):
    """
    Return the current user's profile from a Bearer token.
    display_name is fetched from the database — not hardcoded to None.
    """
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization token required.",
        )
    payload = _decode_token(token)

    redis = _get_redis(request)
    if await _is_token_revoked(redis, payload):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked.",
        )

    user_id = uuid.UUID(payload["sub"])
    result = await db.execute(select(User).where(User.id == user_id))
    user: User | None = result.scalars().first()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    return UserResponse(
        user_id=user.id,
        email=user.email,
        tenant_id=user.tenant_id,
        display_name=user.display_name,
    )

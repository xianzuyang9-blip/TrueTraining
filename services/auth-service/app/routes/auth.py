"""
auth-service/app/routes/auth.py

Authentication endpoints.
All tokens embed tenant_id — ADR-005.
All auth events are published to the event bus — ADR-006.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_db
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType

logger = logging.getLogger(__name__)

router = APIRouter()

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
_JWT_SECRET = os.environ.get("JWT_SECRET", "")
if not _JWT_SECRET:
    if os.environ.get("ENVIRONMENT", "development") == "production":
        raise RuntimeError("JWT_SECRET must be set in production")
    _JWT_SECRET = "dev-secret-change-me"
    logger.warning("JWT_SECRET not set — using insecure dev default. Set JWT_SECRET in production.")
_JWT_ALGORITHM = os.environ.get("JWT_ALGORITHM", "HS256")
_JWT_EXPIRE_M = int(os.environ.get("JWT_EXPIRE_MINUTES", "60"))

_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)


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
    }
    return jwt.encode(payload, _JWT_SECRET, algorithm=_JWT_ALGORITHM)

def _decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, _JWT_SECRET, algorithms=[_JWT_ALGORITHM])
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired token: {e}",
        )


async def _resolve_tenant_by_slug(db: AsyncSession, tenant_slug: str):
    from shared.db.session import Base
    from sqlalchemy import text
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

    from shared.db.session import Base
    from sqlalchemy import text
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

    from shared.db.session import Base
    from sqlalchemy import text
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


@router.post("/refresh", response_model=TokenResponse)
async def refresh(token: str = Depends(_oauth2_scheme)):
    """Refresh a JWT before expiry. Uses Bearer token from Authorization header."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization token required.",
        )
    payload = _decode_token(token)
    new_token = _create_token(
        uuid.UUID(payload["sub"]),
        uuid.UUID(payload["tenant_id"]),
        payload["email"],
    )
    return TokenResponse(access_token=new_token)


@router.get("/me", response_model=UserResponse)
async def me(token: str = Depends(_oauth2_scheme)):
    """Return the current user from a Bearer token."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization token required.",
        )
    payload = _decode_token(token)
    return UserResponse(
        user_id=uuid.UUID(payload["sub"]),
        email=payload["email"],
        tenant_id=uuid.UUID(payload["tenant_id"]),
        display_name=None,
    )

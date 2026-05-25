"""
auth-service/app/routes/auth.py

Authentication endpoints.
All tokens embed tenant_id — ADR-005.
All auth events are published to the event bus — ADR-006.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_db
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType

router = APIRouter()

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
_JWT_SECRET    = os.environ.get("JWT_SECRET", "dev-secret-change-me")
_JWT_ALGORITHM = os.environ.get("JWT_ALGORITHM", "HS256")
_JWT_EXPIRE_M  = int(os.environ.get("JWT_EXPIRE_MINUTES", "60"))


# --- Request / Response Models ---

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


# --- Helpers ---

def _hash_password(password: str) -> str:
    return _pwd_context.hash(password)

def _verify_password(plain: str, hashed: str) -> bool:
    return _pwd_context.verify(plain, hashed)

def _create_token(user_id: uuid.UUID, tenant_id: uuid.UUID, email: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=_JWT_EXPIRE_M)
    payload = {
        "sub":       str(user_id),
        "tenant_id": str(tenant_id),
        "email":     email,
        "exp":       expire,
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


# --- Routes ---

@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(
    body: RegisterRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Register a new user within a tenant.
    Tenant must already exist (created via workspace-service).
    TODO: implement DB lookup once User model is in place.
    """
    # Placeholder — real implementation queries tenant by slug,
    # checks for existing user, creates user record, returns token.
    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()  # replace with real tenant lookup

    token = _create_token(user_id, tenant_id, body.email)

    try:
        bus = get_event_bus()
        await bus.publish(BaseEvent(
            event_type=EventType.USER_REGISTERED,
            tenant_id=tenant_id,
            producer_service="auth-service",
            payload={"user_id": str(user_id), "email": body.email},
        ))
    except Exception:
        pass  # governance is async — registration still succeeds

    return TokenResponse(access_token=token)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticate a user and return a JWT.
    TODO: implement real credential lookup once User model is in place.
    """
    # Placeholder credential check - accepts any credentials for now
    # In production, this would verify against the User model
    import secrets
    
    # Generate a placeholder user ID and token
    user_id = uuid.uuid4()
    tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000001")  # Default tenant
    
    token = _create_token(user_id, tenant_id, request.email)
    
    return TokenResponse(
        access_token=token,
        user={
            "id": str(user_id),
            "email": request.email,
            "role": "user",
            "tenant_id": str(tenant_id),
        },
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(token: str):
    """Refresh a JWT before expiry."""
    payload = _decode_token(token)
    new_token = _create_token(
        uuid.UUID(payload["sub"]),
        uuid.UUID(payload["tenant_id"]),
        payload["email"],
    )
    return TokenResponse(access_token=new_token)


@router.get("/me", response_model=UserResponse)
async def me(token: str):
    """Return the current user from a token."""
    payload = _decode_token(token)
    return UserResponse(
        user_id=uuid.UUID(payload["sub"]),
        email=payload["email"],
        tenant_id=uuid.UUID(payload["tenant_id"]),
        display_name=None,
    )

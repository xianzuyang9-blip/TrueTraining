"""
Shared fixtures for TrueTraining integration tests.

Provides:
- JWT generation helpers (using the same dev secret as the services)
- Project-root sys.path setup so ``shared.*`` imports resolve
- Patched health-check dependencies (Postgres / Redis → always-ok)
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

# ---------------------------------------------------------------------------
# Ensure project root and shared/ are on sys.path
# ---------------------------------------------------------------------------
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

_SHARED_DIR = os.path.join(_PROJECT_ROOT, "shared")
if _SHARED_DIR not in sys.path:
    sys.path.insert(0, _SHARED_DIR)

# ---------------------------------------------------------------------------
# JWT helpers — matches the dev secret used by the real services
# ---------------------------------------------------------------------------
_JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
_JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")


def make_jwt(
    user_id=None,
    tenant_id=None,
    email="test@example.com",
):
    """Create a signed JWT matching the TrueTraining auth format."""
    from jose import jwt as jose_jwt

    uid = user_id or uuid.uuid4()
    tid = tenant_id or uuid.uuid4()
    expire = datetime.now(timezone.utc) + timedelta(hours=1)
    payload = {
        "sub": str(uid),
        "tenant_id": str(tid),
        "email": email,
        "exp": expire,
    }
    return jose_jwt.encode(payload, _JWT_SECRET, algorithm=_JWT_ALGORITHM)


@pytest.fixture
def make_jwt_token():
    """Expose the JWT factory so individual tests can craft tokens."""
    return make_jwt

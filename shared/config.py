"""
shared/config.py

Single source of truth for JWT configuration.
All services must import JWT_SECRET and JWT_ALGORITHM from here.
Never define JWT_SECRET defaults in individual services.

SEC-06: JWT_SECRET must be explicitly set via environment variable.
        Empty or known-dev values cause RuntimeError in production.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

_INSECURE_DEFAULTS = {
    "dev-secret-change-me",
    "change-me-in-production",
    "change-me-in-production-generate-with-openssl-rand-hex-32",
    "",
}

JWT_SECRET = os.getenv("JWT_SECRET", "")

_is_production = os.getenv("ENVIRONMENT", "development") == "production"

if not JWT_SECRET:
    if _is_production:
        raise RuntimeError("JWT_SECRET must be set in production. Generate with: openssl rand -hex 32")
    JWT_SECRET = "dev-secret-change-me"
    logger.warning("JWT_SECRET not set — using insecure dev default. Set JWT_SECRET in production.")
elif JWT_SECRET in _INSECURE_DEFAULTS and _is_production:
    raise RuntimeError(
        f"JWT_SECRET is set to a known-insecure value ('{JWT_SECRET}'). "
        "Generate a strong secret with: openssl rand -hex 32"
    )

JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))

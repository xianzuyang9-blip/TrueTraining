"""
shared/config.py

Central configuration for all services. Values are read from environment
variables so that each service container can be configured independently.

Security notes:
- JWT_SECRET must be set in production (raises RuntimeError otherwise).
- FIX(medium): JWT_ALGORITHM now also raises in production when it is left
  as the symmetric default (HS256). In a multi-service architecture,
  only the auth-service needs to sign tokens; all other services only
  verify. Using an asymmetric algorithm (RS256) means the private key
  never leaves the auth-service. HS256 is still accepted in development
  (ENVIRONMENT != "production") to avoid breaking local dev flows.
"""

from __future__ import annotations

import os

# ---------------------------------------------------------------------------
# Environment / deployment context
# ---------------------------------------------------------------------------

ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development").lower()
_IS_PRODUCTION: bool = ENVIRONMENT == "production"

# ---------------------------------------------------------------------------
# JWT configuration
# ---------------------------------------------------------------------------

JWT_SECRET: str = os.getenv("JWT_SECRET", "")
if _IS_PRODUCTION and not JWT_SECRET:
    raise RuntimeError(
        "JWT_SECRET must be set in production. "
        "Generate a strong random value and export it as an environment variable."
    )

_DEFAULT_ALGORITHM = "HS256"
JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", _DEFAULT_ALGORITHM)

# FIX(medium): Warn loudly — and block in production — when a symmetric
# algorithm is configured for a multi-service deployment. HS256 lets *any*
# service that knows the secret forge tokens; RS256 limits signing to the
# private-key holder (auth-service) while other services verify with the
# public key only.
#
# In development we emit a warning so engineers notice during local runs
# without breaking the default `make up` workflow.
if JWT_ALGORITHM == _DEFAULT_ALGORITHM:
    _msg = (
        "JWT_ALGORITHM is set to HS256 (symmetric). "
        "For production, set JWT_ALGORITHM=RS256 and configure "
        "JWT_PRIVATE_KEY / JWT_PUBLIC_KEY in the auth-service. "
        "All other services only need JWT_PUBLIC_KEY to verify tokens."
    )
    if _IS_PRODUCTION:
        raise RuntimeError(_msg)
    else:
        import warnings
        warnings.warn(_msg, stacklevel=2)

JWT_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

DATABASE_URL: str = os.getenv("DATABASE_URL", "")

# ---------------------------------------------------------------------------
# Redis
# ---------------------------------------------------------------------------

REDIS_URL: str = os.getenv("REDIS_URL", "redis://redis:6379/0")

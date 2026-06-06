"""
shared/lifespan.py

Shared lifespan factory for all FastAPI services.
Eliminates the duplicated startup/shutdown boilerplate
across every service main.py.

Fixes applied:
FIX(medium) L-1: Missing DATABASE_URL or REDIS_URL were silently ignored.
  The service would start up, accept requests, and fail later at query
  time with an obscure error. Both variables are now required — startup
  aborts with a clear RuntimeError if either is absent so misconfigured
  deployments are caught immediately in compose / CI logs.
FIX(medium) L-2: init_db() was called without error handling. An invalid
  DATABASE_URL (wrong scheme, bad host, etc.) raised an unhandled
  SQLAlchemyError that printed a raw traceback with no service context.
  The call is now wrapped in a try/except that logs the service name and
  the underlying error before re-raising so operators know exactly which
  service failed and why.
FIX(medium) L-3: JWT_SECRET was not validated at startup. In development
  an empty secret causes jose.jwt.decode to raise at request time with a
  cryptic error rather than at startup where the cause is obvious. We now
  check for a non-empty JWT_SECRET (and non-empty JWT_ALGORITHM) during
  the startup phase so misconfigured services fail fast before accepting
  any traffic. Production enforcement is already handled by shared/config.py;
  this check adds defence-in-depth for development environments.
FIX(low)   L-4: Engine connection pool was never disposed on shutdown.
  Containers that restart (e.g. during rolling deploys) leaked idle
  Postgres connections until the server-side idle timeout closed them.
  dispose_db() is now called in the teardown phase.
FIX(high)  P1-A: app.state.redis was never set. auth-service's _get_redis()
  dependency raised RuntimeError on every request, making every auth
  endpoint (login, register, logout, refresh, me) return HTTP 500.
  A dedicated aioredis client is now created from REDIS_URL at startup
  and assigned to app.state.redis. It is closed cleanly on shutdown.
  This client is separate from the EventBus client — same REDIS_URL,
  independent connection pool — so auth key operations and Streams
  operations do not share connection state.

Usage:
    from shared.lifespan import create_lifespan
    app = FastAPI(lifespan=create_lifespan("my-service"))
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI

from shared.db.session import init_db, dispose_db
from shared.events.bus import init_event_bus, EventBus

logger = logging.getLogger(__name__)


def create_lifespan(service_name: str):
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        logger.info("%s starting up", service_name)

        # FIX(medium) L-1: fail fast if required env vars are missing.
        db_url = os.getenv("DATABASE_URL")
        if not db_url:
            raise RuntimeError(
                f"{service_name}: DATABASE_URL is not set. "
                "Check your .env file or compose environment block."
            )

        redis_url = os.getenv("REDIS_URL")
        if not redis_url:
            raise RuntimeError(
                f"{service_name}: REDIS_URL is not set. "
                "Check your .env file or compose environment block."
            )

        # FIX(medium) L-3: validate JWT_SECRET early so auth failures surface
        # at startup rather than mid-request with a cryptic jose error.
        # Production enforcement is already in shared/config.py; this check
        # adds a clear message for development environments where ENVIRONMENT
        # is not set to 'production'.
        jwt_secret = os.getenv("JWT_SECRET", "")
        if not jwt_secret:
            raise RuntimeError(
                f"{service_name}: JWT_SECRET is not set. "
                "Set JWT_SECRET in your .env file or compose environment block."
            )

        jwt_algorithm = os.getenv("JWT_ALGORITHM", "")
        if not jwt_algorithm:
            raise RuntimeError(
                f"{service_name}: JWT_ALGORITHM is not set. "
                "Set JWT_ALGORITHM (e.g. HS256 for dev, RS256 for production)."
            )

        # FIX(medium) L-2: wrap init_db so startup errors are attributed
        # to the specific service and surfaced with a clear message.
        try:
            init_db(db_url)
        except Exception as exc:
            logger.critical(
                "%s: database initialisation failed: %s", service_name, exc
            )
            raise RuntimeError(
                f"{service_name}: failed to initialise database — {exc}"
            ) from exc

        bus: EventBus | None = None
        try:
            bus = init_event_bus(redis_url)
            await bus.connect()
            app.state.event_bus = bus
        except Exception as exc:
            logger.critical(
                "%s: event bus initialisation failed: %s", service_name, exc
            )
            raise RuntimeError(
                f"{service_name}: failed to connect event bus — {exc}"
            ) from exc

        # FIX(high) P1-A: initialise a dedicated Redis client for auth-service
        # (and any other service that needs raw Redis operations such as
        # rate-limiting and token denylisting). This is separate from the
        # EventBus client so that Streams operations and key operations
        # do not share a connection pool or interfere with each other.
        try:
            import redis.asyncio as aioredis  # local import — not all services need aioredis directly
            redis_client = aioredis.from_url(
                redis_url, encoding="utf-8", decode_responses=True
            )
            app.state.redis = redis_client
            logger.info("%s: Redis client initialised on app.state.redis", service_name)
        except Exception as exc:
            logger.critical(
                "%s: Redis client initialisation failed: %s", service_name, exc
            )
            raise RuntimeError(
                f"{service_name}: failed to initialise Redis client — {exc}"
            ) from exc

        logger.info("%s startup complete", service_name)
        yield

        # Teardown — close Redis client before disconnecting bus so any
        # in-flight auth operations finish before the pool is torn down.
        if hasattr(app.state, "redis") and app.state.redis is not None:
            try:
                await app.state.redis.aclose()
                logger.info("%s: Redis client closed", service_name)
            except Exception as exc:
                logger.warning("%s: error closing Redis client: %s", service_name, exc)

        if bus:
            await bus.disconnect()

        # FIX(low) L-4: dispose the engine pool so Postgres connections are
        # cleanly closed rather than leaked on container shutdown.
        await dispose_db()
        logger.info("%s shut down", service_name)

    return lifespan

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

from shared.db.session import init_db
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

        logger.info("%s startup complete", service_name)
        yield

        if bus:
            await bus.disconnect()

        logger.info("%s shut down", service_name)

    return lifespan

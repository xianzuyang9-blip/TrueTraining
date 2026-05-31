"""
shared/lifespan.py

Shared lifespan factory for all FastAPI services.
Eliminates the duplicated startup/shutdown boilerplate
across every service main.py.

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

        db_url = os.getenv("DATABASE_URL")
        if db_url:
            init_db(db_url)

        bus: EventBus | None = None
        redis_url = os.getenv("REDIS_URL")
        if redis_url:
            bus = init_event_bus(redis_url)
            await bus.connect()
            app.state.event_bus = bus

        yield

        if bus:
            await bus.disconnect()

        logger.info("%s shut down", service_name)

    return lifespan

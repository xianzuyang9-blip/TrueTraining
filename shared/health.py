"""Shared health check dependency for all services.

Provides downstream dependency verification (PostgreSQL, Redis) so that
/health endpoints return "degraded" when a dependency is unreachable
rather than always reporting "ok".
"""

from __future__ import annotations

import logging
import os
from typing import Dict

logger = logging.getLogger(__name__)


async def check_postgres() -> bool:
    try:
        from shared.db.session import get_db
        async for db in get_db():
            await db.execute(__import__("sqlalchemy").text("SELECT 1"))
            return True
    except Exception as exc:
        logger.error("Postgres health check failed: %s", exc)
        return False


async def check_redis() -> bool:
    try:
        from shared.events.bus import get_event_bus
        bus = get_event_bus()
        if bus._client is None:
            return False
        return await bus._client.ping()
    except Exception as exc:
        logger.error("Redis health check failed: %s", exc)
        return False


async def build_health_payload(service_name: str) -> Dict:
    """Return a dict suitable for a HealthResponse model.

    Checks Postgres and Redis availability. If either is down the overall
    status is "degraded"; if both are up it is "ok".
    """
    pg_ok = await check_postgres()
    redis_ok = await check_redis()

    checks = {"postgres": "ok" if pg_ok else "down", "redis": "ok" if redis_ok else "down"}
    overall = "ok" if (pg_ok and redis_ok) else "degraded"

    return {"status": overall, "service": service_name, "checks": checks}

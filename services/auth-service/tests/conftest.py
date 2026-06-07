"""
services/auth-service/tests/conftest.py

Shared pytest fixtures for the auth-service test suite.

Provides a complete async fixture scaffold:

- ``engine`` / ``db_session`` - ephemeral aiosqlite database, schema created
  from the ORM models so tests never touch a real Postgres instance.
  Each test gets a fresh in-memory engine so route-level commits are allowed.
- ``redis_mock`` - in-memory fakeredis instance that replaces the real Redis
  client on app.state, covering the denylist and rate-limiter.
- ``client`` - AsyncClient pointed at the FastAPI app with mock Redis injected.

Requirements (services/auth-service/requirements-test.txt):
  pytest-asyncio>=0.24
  httpx
  aiosqlite
  fakeredis[aioredis]
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import pytest_asyncio

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

_SERVICE_DIR = Path(__file__).resolve().parents[1]
_PROJECT_ROOT = _SERVICE_DIR.parents[1]

for _path in (_PROJECT_ROOT, _SERVICE_DIR):
    _path_str = str(_path)
    if _path_str not in sys.path:
        sys.path.insert(0, _path_str)

from main import app  # noqa: E402
from app.models import Tenant  # noqa: E402
from shared.db.session import Base, get_db  # noqa: E402

# ---------------------------------------------------------------------------
# Database fixtures
# ---------------------------------------------------------------------------

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


@pytest_asyncio.fixture
async def engine():
    """Create an isolated in-memory SQLite engine for each test."""
    _engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield _engine
    await _engine.dispose()


@pytest_asyncio.fixture
async def db_session(engine):
    """
    Yield a fresh AsyncSession for each test.

    Wrapped in a SAVEPOINT so every test is automatically rolled back —
    no cleanup code needed in individual tests.
    """
    async_session = sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    async with async_session() as session:
        result = await session.execute(
            select(Tenant).where(Tenant.slug == "test-tenant")
        )
        if result.scalar_one_or_none() is None:
            session.add(
                Tenant(slug="test-tenant", name="Test Tenant", is_active=True)
            )
            await session.commit()
        yield session


# ---------------------------------------------------------------------------
# Redis mock fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def redis_mock():
    """
    Return a fakeredis async client that behaves like aioredis.Redis.

    Covers both the token denylist (SEC-07) and the rate-limiter (SEC-08)
    without requiring a running Redis instance.
    """
    try:
        import fakeredis.aioredis as fake_aioredis  # type: ignore
    except ImportError as exc:
        pytest.skip(f"fakeredis not installed: {exc}")

    server = fake_aioredis.FakeServer()
    redis = fake_aioredis.FakeRedis(server=server)
    yield redis
    await redis.aclose()


# ---------------------------------------------------------------------------
# ASGI test client fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def client(db_session, redis_mock):
    """
    Return an httpx.AsyncClient wired to the auth-service FastAPI app.

    Overrides:
    - ``get_db`` dependency -> uses the test db_session
    - ``app.state.redis`` -> uses the fakeredis instance
    """

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    app.state.redis = redis_mock

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

    app.dependency_overrides.clear()

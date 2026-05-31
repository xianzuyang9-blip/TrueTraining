"""
services/auth-service/tests/conftest.py

Shared pytest fixtures for the auth-service test suite.

Provides a complete async fixture scaffold:

- ``engine`` / ``db_session`` - ephemeral aiosqlite database, schema created
  from the ORM models so tests never touch a real Postgres instance.
  Each test is wrapped in a SAVEPOINT and auto-rolled-back.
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

import pytest
import pytest_asyncio

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from services.auth_service.app.main import app  # noqa: E402
from shared.db.session import Base, get_db  # noqa: E402

# ---------------------------------------------------------------------------
# Database fixtures
# ---------------------------------------------------------------------------

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


@pytest_asyncio.fixture(scope="session")
async def engine():
    """Create a shared in-memory SQLite engine for the whole test session."""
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
        async with session.begin_nested():  # SAVEPOINT
            yield session
        await session.rollback()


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

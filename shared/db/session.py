"""
shared/db/session.py

Async SQLAlchemy session factory with tenant-scoped RLS support.
ADR-005: multi-tenancy from initialization.

Every database session sets the Postgres session variable
app.current_tenant so RLS policies activate automatically
on all tables that have them enabled.

The session variable name is ``app.current_tenant`` — this must match
the name used in RLS policy expressions:
  current_setting('app.current_tenant', true)::uuid

SET LOCAL scopes the variable to the current transaction.  Because
many routes call db.commit() mid-request (e.g. insert → commit →
then query), we register a ``after_transaction_end`` hook on the
sync engine that re-issues SET LOCAL when a new transaction begins
inside the same connection.  This guarantees RLS stays active for
the entire lifetime of the session.

Fixes applied:
FIX(low) S-1: add dispose_db() so the shared lifespan teardown can
  cleanly close all pooled connections on shutdown instead of leaking
  them. Called from shared/lifespan.py during the shutdown phase.
"""

from __future__ import annotations

import uuid
from typing import AsyncGenerator, Optional

from fastapi import Depends
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from shared.middleware.tenant import get_tenant_id


_RLS_VAR = "app.current_tenant"
_TT_TENANT_KEY = "_tt_tenant_id"


class Base(DeclarativeBase):
    pass


_engine = None
_session_factory = None


def init_db(database_url: str, echo: bool = False):
    global _engine, _session_factory

    is_sqlite = database_url.startswith("sqlite")

    engine_kwargs = {
        "echo": echo,
        "pool_pre_ping": True,
    }

    if not is_sqlite:
        engine_kwargs["pool_size"] = 10
        engine_kwargs["max_overflow"] = 20

    _engine = create_async_engine(
        database_url,
        **engine_kwargs,
    )

    if not is_sqlite:
        _install_rls_hook(_engine)

    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def dispose_db() -> None:
    """FIX(low) S-1: Dispose the engine connection pool on shutdown.

    Called by shared/lifespan.py during the teardown phase so all pooled
    Postgres connections are cleanly closed rather than leaked when a
    service container stops.
    """
    global _engine
    if _engine is not None:
        await _engine.dispose()


def _install_rls_hook(engine) -> None:
    @event.listens_for(engine.sync_engine, "after_transaction_end")
    def _reissue_rls_on_new_txn(conn, transaction):
        tid = conn.info.get(_TT_TENANT_KEY)
        if tid is not None and conn.in_transaction():
            conn.execute(
                text(f"SET LOCAL {_RLS_VAR} = :tid"),
                {"tid": tid},
            )


def _is_postgres(session: AsyncSession) -> bool:
    dialect = getattr(session.bind, "dialect", None)
    return dialect is not None and dialect.name == "postgresql"


async def _set_rls_variable(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    if _is_postgres(session):
        await session.execute(
            text(f"SET LOCAL {_RLS_VAR} = :tid"),
            {"tid": str(tenant_id)},
        )
        conn = await session.connection()
        conn.connection.info[_TT_TENANT_KEY] = str(tenant_id)


async def get_db(
    tenant_id: Optional[uuid.UUID] = None
) -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency that yields a tenant-scoped DB session.

    If tenant_id is provided, sets app.current_tenant so
    Postgres RLS policies activate on all queries in this session.
    """
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() at startup.")

    async with _session_factory() as session:
        if tenant_id is not None:
            await _set_rls_variable(session, tenant_id)
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_tenant_db(
    tenant_id: uuid.UUID = Depends(get_tenant_id),
) -> AsyncGenerator[AsyncSession, None]:
    """
    Shared FastAPI dependency: resolves tenant_id from JWT via
    get_tenant_id, then opens a tenant-scoped DB session with RLS.

    Replaces per-service local get_tenant_db definitions.

    Usage:
    from shared.db.session import get_tenant_db

    @router.get("/items")
    async def list_items(
        db: AsyncSession = Depends(get_tenant_db),
    ):
        ...
    """
    async for session in get_db(tenant_id):
        yield session

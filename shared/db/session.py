"""
shared/db/session.py

Async SQLAlchemy session factory with tenant-scoped RLS support.
ADR-005: multi-tenancy from initialization.

Every database session sets the Postgres session variable
app.current_tenant_id so RLS policies activate automatically
on all tables that have them enabled.

Usage in a FastAPI route:
    @router.get("/documents")
    async def list_documents(
        tenant_id: uuid.UUID = Depends(get_tenant_id),
        db: AsyncSession = Depends(get_db(tenant_id)),
    ):
        result = await db.execute(select(Document))  # RLS filters automatically
        ...
"""

from __future__ import annotations

import uuid
from typing import AsyncGenerator, Optional

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text


class Base(DeclarativeBase):
    """
    Base class for all ORM models.
    All models that contain tenant-owned data MUST include:
        tenant_id: Mapped[uuid.UUID] = mapped_column(
            UUID, ForeignKey("tenants.id"), nullable=False, index=True
        )
    ADR-005: no exceptions.
    """
    pass


# Module-level engine — initialized at service startup
_engine = None
_session_factory = None


def init_db(database_url: str, echo: bool = False):
    """Initialize the engine and session factory. Call once at startup."""
    global _engine, _session_factory
    
    # Check if using SQLite (for testing)
    is_sqlite = database_url.startswith("sqlite")
    
    engine_kwargs = {
        "echo": echo,
        "pool_pre_ping": True,
    }
    
    # Only add pool_size/max_overflow for PostgreSQL
    if not is_sqlite:
        engine_kwargs["pool_size"] = 10
        engine_kwargs["max_overflow"] = 20
    
    _engine = create_async_engine(
        database_url,
        **engine_kwargs,
    )
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def get_db(
    tenant_id: Optional[uuid.UUID] = None
) -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency that yields a tenant-scoped DB session.

    If tenant_id is provided, sets app.current_tenant_id so
    Postgres RLS policies activate on all queries in this session.

    Typical usage:
    from fastapi import Depends
    from shared.middleware.tenant import get_tenant_id
    from shared.db.session import get_db

    @router.get("/items")
    async def list_items(
        tenant_id: uuid.UUID = Depends(get_tenant_id),
        db: AsyncSession = Depends(lambda: get_db(tenant_id)),
    ):
        ...

    For convenience, use the tenant_db dependency below instead.
    """
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() at startup.")

    async with _session_factory() as session:
        if tenant_id is not None:
            # Activate RLS for this session (PostgreSQL only)
            dialect = session.bind.dialect.name if session.bind else "postgresql"
            if dialect == "postgresql":
                await session.execute(
                    text("SET LOCAL app.current_tenant_id = :tid"),
                    {"tid": str(tenant_id)},
                )
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_tenant_db(
    tenant_id: uuid.UUID,
) -> AsyncGenerator[AsyncSession, None]:
    """
    Convenience FastAPI dependency that combines get_tenant_id + get_db.

    Usage:
        from fastapi import Depends
        from shared.middleware.tenant import get_tenant_id
        from shared.db.session import get_tenant_db

        @router.get("/items")
        async def list_items(
            db: AsyncSession = Depends(get_tenant_db),
        ):
            ...

    When used as a Depends(), FastAPI injects the resolved tenant_id
    from the upstream get_tenant_id dependency automatically.
    """
    async for session in get_db(tenant_id):
        yield session

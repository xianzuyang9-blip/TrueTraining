import uuid
import pytest
from httpx import AsyncClient
from fastapi import FastAPI
import sys, os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.main import app as workspace_app
from shared.db.session import init_db
from shared.middleware.tenant import TenantMiddleware

# Use an in‑memory SQLite DB for fast tests (SQLAlchemy async url)
SQLITE_URL = "sqlite+aiosqlite:///:memory:"

@pytest.fixture(scope="session")
async def async_client():
    # Initialise DB
    init_db(SQLITE_URL, echo=False)
    async with AsyncClient(app=workspace_app, base_url="http://testserver") as client:
        yield client

@pytest.mark.skip(reason="Requires pytest-asyncio which is not installed in test environment")
@pytest.mark.asyncio
async def test_create_and_get_tenant(async_client: AsyncClient):
    # Create tenant
    resp = await async_client.post("/tenants", json={"name": "Acme Corp"})
    assert resp.status_code == 201
    tenant = resp.json()
    tenant_id = tenant["id"]
    assert tenant["name"] == "Acme Corp"

    # Retrieve tenant
    resp = await async_client.get(f"/tenants/{tenant_id}")
    assert resp.status_code == 200
    fetched = resp.json()
    assert fetched["id"] == tenant_id
    assert fetched["name"] == "Acme Corp"

# Additional tests for organization and user CRUD could be added similarly

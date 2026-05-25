import uuid
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
import sys, os

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.main import app as workspace_app
from shared.db.session import init_db

SQLITE_URL = "sqlite+aiosqlite:///:memory:"


@pytest_asyncio.fixture(scope="session")
async def async_client():
    init_db(SQLITE_URL, echo=False)
    transport = ASGITransport(app=workspace_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.mark.asyncio
async def test_create_and_get_tenant(async_client: AsyncClient):
    resp = await async_client.post("/tenants", json={"name": "Acme Corp", "slug": "acme-corp"})
    assert resp.status_code in {200, 201}
    tenant = resp.json()
    tenant_id = tenant["id"]
    assert tenant["name"] == "Acme Corp"

    resp = await async_client.get(f"/tenants/{tenant_id}")
    assert resp.status_code == 200
    fetched = resp.json()
    assert fetched["id"] == tenant_id
    assert fetched["name"] == "Acme Corp"

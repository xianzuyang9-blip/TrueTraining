import uuid
import pytest
from httpx import AsyncClient
from fastapi import FastAPI
import sys, os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.main import app as ingestion_app
from shared.db.session import init_db
from shared.middleware.tenant import TenantMiddleware

# Use an in‑memory SQLite DB for tests
def get_test_db_url() -> str:
    return "sqlite+aiosqlite:///:memory:"

@pytest.fixture(scope="session")
async def async_client():
    # Initialise DB for the ingestion service
    init_db(get_test_db_url(), echo=False)
    async with AsyncClient(app=ingestion_app, base_url="http://testserver") as client:
        yield client

@pytest.mark.skip(reason="Requires pytest-asyncio which is not installed in test environment")
@pytest.mark.asyncio
async def test_upload_document(async_client: AsyncClient):
    # Create a tiny text file payload
    file_content = b"Hello world. This is a test document."
    files = {"file": ("test.txt", file_content, "text/plain")}
    # Simulate a tenant – set header x-tenant-id (TenantMiddleware expects a header; we'll use it directly)
    headers = {"x-tenant-id": str(uuid.uuid4())}
    response = await async_client.post("/documents", files=files, headers=headers)
    assert response.status_code == 200 or response.status_code == 201
    data = response.json()
    assert "id" in data
    assert data["status"] in {"uploaded", "processed"}
    # Fetch the document metadata
    doc_id = data["id"]
    meta_resp = await async_client.get(f"/documents/{doc_id}", headers=headers)
    assert meta_resp.status_code == 200
    meta = meta_resp.json()
    assert meta["filename"] == "test.txt"
    assert meta["status"] in {"uploaded", "processed"}

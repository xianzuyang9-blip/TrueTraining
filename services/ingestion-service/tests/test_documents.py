import uuid
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
import sys, os

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.main import app as ingestion_app
from shared.db.session import init_db

SQLITE_URL = "sqlite+aiosqlite:///:memory:"


@pytest_asyncio.fixture(scope="session")
async def async_client():
    init_db(SQLITE_URL, echo=False)
    transport = ASGITransport(app=ingestion_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.mark.asyncio
async def test_upload_document(async_client: AsyncClient):
    file_content = b"Hello world. This is a test document."
    files = {"file": ("test.txt", file_content, "text/plain")}
    headers = {"x-tenant-id": str(uuid.uuid4())}

    response = await async_client.post("/documents", files=files, headers=headers)
    assert response.status_code in {200, 201}
    data = response.json()
    assert "id" in data
    assert data["status"] in {"uploaded", "processed"}

    doc_id = data["id"]
    meta_resp = await async_client.get(f"/documents/{doc_id}", headers=headers)
    assert meta_resp.status_code == 200
    meta = meta_resp.json()
    assert meta["filename"] == "test.txt"
    assert meta["status"] in {"uploaded", "processed"}

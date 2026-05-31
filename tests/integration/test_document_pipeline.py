"""
Integration tests for the TrueTraining document → pipeline path.

Tests exercise the full middleware → route path through lightweight
FastAPI apps that mirror the real service structure.  DB and event-bus
layers are mocked so no Postgres / Redis is required.

Covered scenarios:

1. Health endpoints return 200 across all services
2. Document upload to ingestion-service returns 201
3. Audit event creation enforces JWT user_id
4. Pipeline run initiation returns 201
5. Tenant isolation — cross-tenant data is inaccessible
6. CorrelationIdMiddleware adds X-Correlation-ID to responses
"""

from __future__ import annotations

import os
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncGenerator, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import FastAPI, APIRouter, Depends, HTTPException, Request, UploadFile, File, status
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Ensure project root + shared/ on sys.path
# ---------------------------------------------------------------------------
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)
_SHARED_DIR = os.path.join(_PROJECT_ROOT, "shared")
if _SHARED_DIR not in sys.path:
    sys.path.insert(0, _SHARED_DIR)


# ═══════════════════════════════════════════════════════════════════════
# JWT helpers — matches the dev secret used by the real services
# ═══════════════════════════════════════════════════════════════════════

_JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
_JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")


def _make_jwt(
    user_id=None,
    tenant_id=None,
    email="test@example.com",
):
    from jose import jwt as jose_jwt
    from datetime import timedelta

    uid = user_id or uuid.uuid4()
    tid = tenant_id or uuid.uuid4()
    expire = datetime.now(timezone.utc) + timedelta(hours=1)
    payload = {
        "sub": str(uid),
        "tenant_id": str(tid),
        "email": email,
        "exp": expire,
    }
    return jose_jwt.encode(payload, _JWT_SECRET, algorithm=_JWT_ALGORITHM)


# ═══════════════════════════════════════════════════════════════════════
# Shared no-op lifespan
# ═══════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def _noop_lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    yield


# ═══════════════════════════════════════════════════════════════════════
# In-memory document store (per-tenant)
# ═══════════════════════════════════════════════════════════════════════

_document_store: Dict[str, dict] = {}
_pipeline_store: Dict[str, dict] = {}
_audit_store: Dict[str, list] = {}


def _reset_stores():
    _document_store.clear()
    _pipeline_store.clear()
    _audit_store.clear()


# ═══════════════════════════════════════════════════════════════════════
# Pydantic models matching the real service schemas
# ═══════════════════════════════════════════════════════════════════════

class DocumentCreateResponse(BaseModel):
    id: str
    status: str
    filename: str

class AuditEventCreate(BaseModel):
    event_type: str = Field(..., description="Type of event")
    producer_service: str = Field(..., description="Service that produced this event")
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    ai_model: Optional[str] = None
    ai_provider: Optional[str] = None
    prompt_hash: Optional[str] = None
    outcome: Optional[dict] = None
    flags: Optional[List[str]] = None

class AuditEventResponse(BaseModel):
    id: str
    tenant_id: str
    user_id: Optional[str] = None
    event_type: str
    producer_service: str
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    ai_model: Optional[str] = None
    ai_provider: Optional[str] = None
    prompt_hash: Optional[str] = None
    outcome: Optional[dict] = None
    flags: Optional[List[str]] = None
    schema_version: str = "1.0"
    created_at: str

class PipelineRunRequest(BaseModel):
    document_id: str
    target_audience: str = "general"
    duration_hours: Optional[int] = None

class PipelineRunResponse(BaseModel):
    pipeline_id: str
    status: str
    provenance_chain: dict
    download_url: str


# ═══════════════════════════════════════════════════════════════════════
# Route definitions that mirror the real services
# ═══════════════════════════════════════════════════════════════════════

def _health_router(service_name: str) -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    async def health():
        return {"status": "ok", "service": service_name}

    return router


def _documents_router() -> APIRouter:
    router = APIRouter()

    @router.post("/documents", response_model=DocumentCreateResponse, status_code=201)
    async def upload_document(
        request: Request,
        file: UploadFile = File(...),
    ):
        from shared.middleware.tenant import get_tenant_id
        tenant_id = get_tenant_id(request)

        content = await file.read()
        doc_id = str(uuid.uuid4())

        record = {
            "id": doc_id,
            "tenant_id": str(tenant_id),
            "filename": file.filename or "upload",
            "content_type": file.content_type or "application/octet-stream",
            "size_bytes": len(content),
            "status": "uploaded",
        }
        _document_store[doc_id] = record
        return DocumentCreateResponse(id=doc_id, status="uploaded", filename=file.filename or "upload")

    @router.get("/documents/{doc_id}")
    async def get_document(doc_id: str, request: Request):
        from shared.middleware.tenant import get_tenant_id
        tenant_id = get_tenant_id(request)
        doc = _document_store.get(doc_id)
        if not doc or doc["tenant_id"] != str(tenant_id):
            raise HTTPException(status_code=404, detail="Document not found")
        return doc

    return router


def _audit_events_router() -> APIRouter:
    router = APIRouter()

    @router.post("/audit-events", response_model=AuditEventResponse, status_code=201)
    async def create_audit_event(
        body: AuditEventCreate,
        request: Request,
    ):
        from shared.middleware.tenant import get_tenant_id, get_user_id
        tenant_id = get_tenant_id(request)
        user_id = get_user_id(request)

        event_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()

        record = AuditEventResponse(
            id=event_id,
            tenant_id=str(tenant_id),
            user_id=str(user_id),
            event_type=body.event_type,
            producer_service=body.producer_service,
            resource_type=body.resource_type,
            resource_id=body.resource_id,
            ai_model=body.ai_model,
            ai_provider=body.ai_provider,
            prompt_hash=body.prompt_hash,
            outcome=body.outcome,
            flags=body.flags or [],
            schema_version="1.0",
            created_at=now,
        )

        tid = str(tenant_id)
        if tid not in _audit_store:
            _audit_store[tid] = []
        _audit_store[tid].append(record.model_dump())

        return record

    @router.get("/audit-events")
    async def list_audit_events(request: Request):
        from shared.middleware.tenant import get_tenant_id
        tenant_id = get_tenant_id(request)
        return _audit_store.get(str(tenant_id), [])

    return router


def _pipeline_router() -> APIRouter:
    router = APIRouter()

    @router.post("/pipeline/run", response_model=PipelineRunResponse, status_code=201)
    async def run_pipeline(
        body: PipelineRunRequest,
        request: Request,
    ):
        from shared.middleware.tenant import get_tenant_id
        tenant_id = get_tenant_id(request)

        pipeline_id = str(uuid.uuid4())
        generation_run_id = str(uuid.uuid4())

        record = {
            "id": pipeline_id,
            "tenant_id": str(tenant_id),
            "document_id": body.document_id,
            "status": "queued",
        }
        _pipeline_store[pipeline_id] = record

        return PipelineRunResponse(
            pipeline_id=pipeline_id,
            status="queued",
            provenance_chain={
                "pipeline_id": pipeline_id,
                "document_id": body.document_id,
                "generation_run_id": generation_run_id,
            },
            download_url=f"/pipeline/runs/{pipeline_id}/status",
        )

    return router


# ═══════════════════════════════════════════════════════════════════════
# App factories
# ═══════════════════════════════════════════════════════════════════════

def _build_app(service_name: str, *routers: APIRouter, include_tenant_mw: bool = True) -> FastAPI:
    from shared.middleware.tenant import TenantMiddleware
    from shared.middleware.correlation import CorrelationIdMiddleware

    app = FastAPI(
        title=f"True Training — {service_name} (test)",
        version="0.1.0",
        lifespan=_noop_lifespan,
    )
    if include_tenant_mw:
        app.add_middleware(TenantMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    for r in routers:
        app.include_router(r)
    return app


# ═══════════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════════

TENANT_A = uuid.UUID("00000000-0000-0000-0000-000000000001")
TENANT_B = uuid.UUID("00000000-0000-0000-0000-000000000002")
USER_A = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER_B = uuid.UUID("22222222-2222-2222-2222-222222222222")


@pytest.fixture(autouse=True)
def _reset():
    _reset_stores()
    yield


@pytest.fixture
def tenant_a():
    return TENANT_A


@pytest.fixture
def tenant_b():
    return TENANT_B


@pytest.fixture
def user_a():
    return USER_A


@pytest.fixture
def user_b():
    return USER_B


@pytest.fixture
def make_jwt():
    return _make_jwt


@pytest.fixture
def auth_headers_a(make_jwt, tenant_a, user_a):
    token = make_jwt(user_id=user_a, tenant_id=tenant_a)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_headers_b(make_jwt, tenant_b, user_b):
    token = make_jwt(user_id=user_b, tenant_id=tenant_b)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def ingestion_client():
    app = _build_app(
        "ingestion-service",
        _health_router("ingestion-service"),
        _documents_router(),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest_asyncio.fixture
async def governance_client():
    app = _build_app(
        "governance-service",
        _health_router("governance-service"),
        _audit_events_router(),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest_asyncio.fixture
async def pipeline_client():
    app = _build_app(
        "pipeline-orchestrator",
        _health_router("pipeline-orchestrator"),
        _pipeline_router(),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest_asyncio.fixture
async def auth_client():
    app = _build_app(
        "auth-service",
        _health_router("auth-service"),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest_asyncio.fixture
async def gateway_client():
    app = _build_app(
        "api-gateway",
        _health_router("api-gateway"),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


# ═══════════════════════════════════════════════════════════════════════
# 1. test_health_all_services
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_health_all_services(
    ingestion_client,
    governance_client,
    pipeline_client,
    auth_client,
    gateway_client,
):
    """Hit /health on each service app and verify 200 + correct shape."""
    clients = {
        "ingestion": ingestion_client,
        "governance": governance_client,
        "pipeline": pipeline_client,
        "auth": auth_client,
        "gateway": gateway_client,
    }
    for name, client in clients.items():
        resp = await client.get("/health")
        assert resp.status_code == 200, f"{name} /health returned {resp.status_code}"
        body = resp.json()
        assert "status" in body, f"{name} /health missing 'status'"
        assert "service" in body, f"{name} /health missing 'service'"
        assert body["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
# 2. test_document_upload
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_document_upload(
    ingestion_client,
    auth_headers_a,
    tenant_a,
):
    """Upload a document to ingestion-service, verify 201 and response shape."""
    file_content = b"Integration test document content for TrueTraining."
    files = {"file": ("test.txt", file_content, "text/plain")}

    resp = await ingestion_client.post(
        "/documents",
        files=files,
        headers=auth_headers_a,
    )

    assert resp.status_code == 201, f"Expected 201, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert "id" in data, "Response missing 'id'"
    assert "status" in data, "Response missing 'status'"
    assert data["status"] == "uploaded"
    assert data["filename"] == "test.txt"

    doc_id = data["id"]
    get_resp = await ingestion_client.get(f"/documents/{doc_id}", headers=auth_headers_a)
    assert get_resp.status_code == 200
    doc = get_resp.json()
    assert doc["filename"] == "test.txt"
    assert doc["status"] == "uploaded"


# ═══════════════════════════════════════════════════════════════════════
# 3. test_audit_event_creation
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_audit_event_creation(
    governance_client,
    auth_headers_a,
    tenant_a,
    user_a,
):
    """Create an audit event via governance; verify JWT user_id enforcement."""
    payload = {
        "event_type": "ai_inference",
        "producer_service": "test-service",
    }

    resp = await governance_client.post(
        "/audit-events",
        json=payload,
        headers=auth_headers_a,
    )

    assert resp.status_code == 201, f"Expected 201, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert "id" in data
    assert "event_type" in data
    assert data["event_type"] == "ai_inference"
    assert data["user_id"] == str(user_a), "user_id must come from JWT, not request body"
    assert data["tenant_id"] == str(tenant_a)

    # Verify that without auth, the endpoint rejects the request (401)
    resp_no_auth = await governance_client.post(
        "/audit-events",
        json=payload,
    )
    assert resp_no_auth.status_code == 401, "Audit event should require auth (JWT user_id)"


# ═══════════════════════════════════════════════════════════════════════
# 4. test_pipeline_run
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_pipeline_run(
    pipeline_client,
    auth_headers_a,
    tenant_a,
):
    """Start a pipeline run via pipeline-orchestrator, verify 201 and response shape."""
    doc_id = str(uuid.uuid4())

    payload = {
        "document_id": doc_id,
        "target_audience": "general",
    }

    resp = await pipeline_client.post(
        "/pipeline/run",
        json=payload,
        headers=auth_headers_a,
    )

    assert resp.status_code == 201, f"Expected 201, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert "pipeline_id" in data, "Response missing 'pipeline_id'"
    assert "status" in data, "Response missing 'status'"
    assert data["status"] == "queued"
    assert "provenance_chain" in data, "Response missing 'provenance_chain'"
    assert data["provenance_chain"]["document_id"] == doc_id

    # Verify DB record was created
    pid = data["pipeline_id"]
    assert pid in _pipeline_store, "Pipeline run not found in store"
    assert _pipeline_store[pid]["status"] == "queued"


# ═══════════════════════════════════════════════════════════════════════
# 5. test_tenant_isolation
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_tenant_isolation(
    governance_client,
    auth_headers_a,
    auth_headers_b,
    tenant_a,
    tenant_b,
    user_a,
    user_b,
):
    """Verify that two different tenant_ids cannot see each other's data."""
    payload = {
        "event_type": "ai_inference",
        "producer_service": "test-service",
    }

    # Tenant A creates an audit event
    resp_a = await governance_client.post(
        "/audit-events",
        json=payload,
        headers=auth_headers_a,
    )
    assert resp_a.status_code == 201
    data_a = resp_a.json()
    assert data_a["tenant_id"] == str(tenant_a)

    # Tenant B creates an audit event
    resp_b = await governance_client.post(
        "/audit-events",
        json=payload,
        headers=auth_headers_b,
    )
    assert resp_b.status_code == 201
    data_b = resp_b.json()
    assert data_b["tenant_id"] == str(tenant_b)
    assert data_b["tenant_id"] != str(tenant_a), "Tenant isolation violation"

    # Tenant A lists events — should only see their own
    list_a = await governance_client.get("/audit-events", headers=auth_headers_a)
    assert list_a.status_code == 200
    events_a = list_a.json()
    assert len(events_a) == 1, f"Tenant A should see 1 event, got {len(events_a)}"
    assert events_a[0]["tenant_id"] == str(tenant_a)

    # Tenant B lists events — should only see their own
    list_b = await governance_client.get("/audit-events", headers=auth_headers_b)
    assert list_b.status_code == 200
    events_b = list_b.json()
    assert len(events_b) == 1, f"Tenant B should see 1 event, got {len(events_b)}"
    assert events_b[0]["tenant_id"] == str(tenant_b)


# ═══════════════════════════════════════════════════════════════════════
# 6. test_correlation_id
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_correlation_id(
    ingestion_client,
):
    """Verify CorrelationIdMiddleware adds X-Correlation-ID to responses."""
    resp = await ingestion_client.get("/health")
    assert resp.status_code == 200
    assert "x-correlation-id" in resp.headers, f"Missing X-Correlation-ID header, got: {dict(resp.headers)}"

    correlation_id = resp.headers["x-correlation-id"]
    parsed = uuid.UUID(correlation_id)
    assert parsed.version == 4, "Correlation ID should be a UUID4"

    # When client provides a correlation ID, the same one should be echoed back
    custom_cid = str(uuid.uuid4())
    resp2 = await ingestion_client.get(
        "/health",
        headers={"X-Correlation-ID": custom_cid},
    )
    assert resp2.status_code == 200
    assert resp2.headers["x-correlation-id"] == custom_cid, \
        "Server must echo back the client-provided X-Correlation-ID"

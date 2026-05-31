"""
API Gateway - Main Application Entry Point.

Fixes applied:
FIX(critical): All proxy routes now require a valid JWT via get_tenant_id /
  get_user_id dependencies. Unauthenticated requests are rejected at the
  gateway before any byte is forwarded to an internal service.
FIX(high): _call_service now accepts both 200 and 201 as success codes.
  Previously only 201 was accepted, causing any service returning 200 to
  retry 3x and then raise a 502, breaking the entire pipeline.
FIX(high): _proxy_request strips hop-by-hop and infrastructure-leaking
  response headers (transfer-encoding, connection, server, x-powered-by,
  via, x-forwarded-for) before returning to the client.
FIX(medium): httpx error detail is no longer forwarded verbatim to clients.
  Internal hostnames / ports are replaced with a generic message.
FIX(medium): Unversioned proxy routes (/auth/{path}, /ingestion/{path},
  etc.) now carry the same auth dependency as the /api/v1/* equivalents.
  The auth-service proxy is intentionally excluded from the JWT guard so
  that /auth/login and /auth/register remain publicly reachable.
FIX(low): Removed the manual 3x retry loop inside _call_service. The
  ResilientHttpClient already retries internally (max_retries=3), so the
  outer loop was producing up to 9 total attempts per step.
FIX(low): download_url in the pipeline response is now rewritten to the
  public gateway path (/api/v1/renderer/packages/{id}/download) instead
  of the internal Docker-network URL that clients can never reach.
FIX(low): Proxy routes enforce a 10 MB request body size cap to prevent
  clients from streaming arbitrarily large payloads to internal services.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from shared.http import CircuitBreakerError, ResilientHttpClient
from shared.middleware.correlation import CorrelationIdMiddleware
from shared.middleware.rate_limit import setup_rate_limiting
from shared.middleware.tenant import TenantMiddleware, get_tenant_id, get_user_id

_log_level = os.getenv("LOG_LEVEL", "INFO")
logging.basicConfig(
    level=logging.getLevelName(_log_level),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "api-gateway"))

# ---------------------------------------------------------------------------
# Service registry
# ---------------------------------------------------------------------------

SERVICES = {
    "auth":      os.getenv("AUTH_SERVICE_URL",          "http://auth-service:8001"),
    "workspace": os.getenv("WORKSPACE_SERVICE_URL",     "http://workspace-service:8002"),
    "ingestion": os.getenv("INGESTION_SERVICE_URL",     "http://ingestion-service:8003"),
    "analysis":  os.getenv("ANALYSIS_ENGINE_URL",       "http://analysis-engine:8004"),
    "governance":os.getenv("GOVERNANCE_SERVICE_URL",    "http://governance-service:8005"),
    "notification": os.getenv("NOTIFICATION_SERVICE_URL", "http://notification-service:8006"),
    "curriculum":os.getenv("CURRICULUM_ENGINE_URL",     "http://curriculum-engine:8007"),
    "pedagogy":  os.getenv("PEDAGOGY_ENGINE_URL",       "http://pedagogy-engine:8008"),
    "quiz":      os.getenv("QUIZ_ENGINE_URL",           "http://quiz-engine:8009"),
    "renderer":  os.getenv("MODULE_RENDERER_URL",       "http://module-renderer:8010"),
    "pipeline":  os.getenv("PIPELINE_ORCHESTRATOR_URL", "http://pipeline-orchestrator:8011"),
    "presence":  os.getenv("PRESENCE_SERVICE_URL",      "http://presence-service:8012"),
    "learner":   os.getenv("LEARNER_PORTAL_URL",        "http://learner-portal:8013"),
}

# Public base URL used to rewrite internal download URLs (FIX low #7).
PUBLIC_BASE_URL: str = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000")

# FIX(low): 10 MB proxy body cap.
_MAX_BODY_BYTES = int(os.getenv("PROXY_MAX_BODY_BYTES", str(10 * 1024 * 1024)))

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

_http_client: Optional[ResilientHttpClient] = None

# FIX(high): response headers that must never be forwarded to clients.
_STRIPPED_RESPONSE_HEADERS = {
    "transfer-encoding", "connection", "keep-alive", "proxy-authenticate",
    "proxy-authorization", "te", "trailers", "upgrade",
    # Infrastructure-leaking headers
    "server", "x-powered-by", "via", "x-forwarded-for", "x-forwarded-host",
    "x-forwarded-proto", "x-real-ip",
}

# Request headers that must never be forwarded upstream.
_STRIPPED_REQUEST_HEADERS = {
    "host", "content-length", "connection", "keep-alive",
    "proxy-authorization", "proxy-authenticate", "te", "trailers",
    "upgrade", "transfer-encoding",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _http_client
    logger.info("%s starting up", os.getenv("SERVICE_NAME"))
    _http_client = ResilientHttpClient(
        max_retries=3,
        base_delay=1.0,
        max_delay=30.0,
        circuit_breaker_threshold=5,
        circuit_breaker_timeout=60.0,
        default_timeout=120.0,
    )
    yield
    if _http_client:
        await _http_client.close()
    logger.info("%s shut down", os.getenv("SERVICE_NAME"))


app = FastAPI(
    title=f"True Training \u2014 {os.getenv('SERVICE_NAME', 'api-gateway')}",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)
setup_rate_limiting(app)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _read_body_capped(request: Request) -> bytes:
    """FIX(low): read the request body up to _MAX_BODY_BYTES; reject larger payloads."""
    body = await request.body()
    if len(body) > _MAX_BODY_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Request body exceeds maximum allowed size of {_MAX_BODY_BYTES // (1024 * 1024)} MB.",
        )
    return body


def _sanitise_response_headers(headers) -> dict:
    """FIX(high): strip hop-by-hop and infrastructure-leaking headers from upstream responses."""
    return {
        k: v for k, v in headers.items()
        if k.lower() not in _STRIPPED_RESPONSE_HEADERS
    }


async def _proxy_request(
    request: Request,
    service_url: str,
    path: str,
) -> JSONResponse:
    """Proxy a request to a backend service with safe header forwarding."""
    if not _http_client:
        raise HTTPException(status_code=503, detail="Service unavailable.")

    body = await _read_body_capped(request)

    url = f"{service_url}/{path}"
    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in _STRIPPED_REQUEST_HEADERS
    }
    try:
        response = await _http_client.request(
            method=request.method,
            url=url,
            headers=fwd_headers,
            content=body,
            params=request.query_params,
        )
        return JSONResponse(
            status_code=response.status_code,
            content=response.json() if response.content else {},
            # FIX(high): sanitise response headers before forwarding.
            headers=_sanitise_response_headers(response.headers),
        )
    except CircuitBreakerError:
        logger.warning("Circuit breaker open for %s", service_url)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable.")
    except httpx.HTTPError:
        # FIX(medium): do not leak internal hostnames / connection details.
        logger.warning("Upstream error proxying to %s/%s", service_url, path)
        raise HTTPException(status_code=502, detail="Upstream service unavailable.")


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {"status": "ok", "service": os.getenv("SERVICE_NAME", "api-gateway")}


# ---------------------------------------------------------------------------
# Pipeline orchestration
# ---------------------------------------------------------------------------

@app.post("/pipeline/ingest-and-generate")
async def ingest_and_generate_pipeline(
    request: Request,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    body = await request.json()
    document_id = body.get("document_id")
    target_audience = body.get("target_audience", "general")
    duration_hours = body.get("duration_hours")

    if not document_id:
        raise HTTPException(status_code=400, detail="document_id is required.")

    if not _http_client:
        raise HTTPException(status_code=503, detail="Service unavailable.")

    fwd_headers = {
        "X-Tenant-ID": str(tenant_id),
        "Authorization": request.headers.get("Authorization", ""),
        "X-Correlation-ID": request.headers.get("X-Correlation-ID", ""),
    }

    async def _call_service(url: str, json_body: dict, step_name: str) -> dict:
        """
        FIX(low): removed the manual 3x retry loop — ResilientHttpClient already
        retries internally (max_retries=3). The outer loop was compounding to 9
        total attempts and masking legitimate failures.
        FIX(high): accept both 200 and 201 as success. Previously only 201 was
        accepted, causing any 200-returning service to exhaust all retries and
        raise a 502, breaking the entire pipeline.
        """
        try:
            resp = await _http_client.post(url, json=json_body, headers=fwd_headers)
            if resp.status_code in (200, 201):
                return resp.json()
            # FIX(medium): log the upstream status but don't echo internal detail to caller.
            logger.warning("%s returned unexpected status %d", step_name, resp.status_code)
            raise HTTPException(
                status_code=502,
                detail=f"{step_name} returned an unexpected response.",
            )
        except CircuitBreakerError:
            logger.error("%s circuit breaker open", step_name)
            raise HTTPException(status_code=503, detail=f"{step_name} service unavailable.")
        except httpx.HTTPError:
            # FIX(medium): scrub internal error detail.
            logger.warning("%s upstream error", step_name)
            raise HTTPException(status_code=502, detail=f"{step_name} service unavailable.")

    analysis_data = await _call_service(
        f"{SERVICES['analysis']}/analyses",
        {"document_id": document_id, "agents": ["summarizer", "concept_mapper", "quiz_generator"], "target_audience": target_audience},
        "Analysis",
    )
    analysis_id = analysis_data["id"]
    logger.info("Analysis completed: %s", analysis_id)

    curriculum_data = await _call_service(
        f"{SERVICES['curriculum']}/curricula",
        {"source_analysis_id": analysis_id, "target_audience": target_audience, "duration_hours": duration_hours},
        "Curriculum generation",
    )
    curriculum_id = curriculum_data["id"]
    logger.info("Curriculum generated: %s", curriculum_id)

    lessons_data = await _call_service(
        f"{SERVICES['pedagogy']}/lessons",
        {"curriculum_id": curriculum_id},
        "Lesson generation",
    )
    lesson_set_id = lessons_data["id"]
    logger.info("Lessons generated: %s", lesson_set_id)

    quizzes_data = await _call_service(
        f"{SERVICES['quiz']}/quizzes",
        {"lesson_set_id": lesson_set_id},
        "Quiz generation",
    )
    quiz_set_id = quizzes_data["id"]
    logger.info("Quizzes generated: %s", quiz_set_id)

    package_data = await _call_service(
        f"{SERVICES['renderer']}/packages",
        {
            "curriculum_id": curriculum_id,
            "lesson_set_id": lesson_set_id,
            "quiz_set_id": quiz_set_id,
            "source_document": f"document-{document_id}",
            "format": "json",
        },
        "Package assembly",
    )
    package_id = package_data["id"]
    logger.info("Training package assembled: %s", package_id)

    # FIX(low): rewrite the internal module-renderer URL to the public gateway
    # path so clients can actually reach the download endpoint.
    public_download_url = f"{PUBLIC_BASE_URL}/api/v1/renderer/packages/{package_id}/download"

    return {
        "pipeline_id": analysis_id,
        "status": "completed",
        "analysis_id": analysis_id,
        "curriculum_id": curriculum_id,
        "lesson_set_id": lesson_set_id,
        "quiz_set_id": quiz_set_id,
        "training_package_id": package_id,
        "download_url": public_download_url,
    }


# ---------------------------------------------------------------------------
# Versioned proxy routes (/api/v1/*) — all require authentication
# FIX(critical): added get_tenant_id + get_user_id dependencies to every
# proxy route. Previously all routes forwarded requests with zero auth check.
# ---------------------------------------------------------------------------

@app.api_route("/api/v1/auth/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_auth_v1(request: Request, path: str):
    # Auth routes are intentionally PUBLIC (login, register, refresh).
    # No JWT dependency here — these endpoints are the token issuance surface.
    return await _proxy_request(request, SERVICES["auth"], f"auth/{path}")


@app.api_route("/api/v1/workspace/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_workspace_v1(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["workspace"], path)


@app.api_route("/api/v1/ingestion/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_ingestion_v1(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["ingestion"], path)


@app.api_route("/api/v1/analysis/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_analysis_v1(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["analysis"], path)


@app.api_route("/api/v1/curriculum/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_curriculum_v1(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["curriculum"], path)


@app.api_route("/api/v1/pedagogy/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_pedagogy_v1(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["pedagogy"], path)


@app.api_route("/api/v1/quiz/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_quiz_v1(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["quiz"], path)


@app.api_route("/api/v1/renderer/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_renderer_v1(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["renderer"], path)


# ---------------------------------------------------------------------------
# Legacy unversioned proxy routes — kept for backwards compatibility but
# now carry the same auth guards as the /api/v1/* equivalents.
# FIX(medium): previously had no auth dependency at all.
# The /auth/* unversioned route stays public for the same reason as above.
# ---------------------------------------------------------------------------

@app.api_route("/auth/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_auth_legacy(request: Request, path: str):
    # Public — token issuance surface (login, register, refresh).
    return await _proxy_request(request, SERVICES["auth"], f"auth/{path}")


@app.api_route("/ingestion/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_ingestion_legacy(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["ingestion"], path)


@app.api_route("/analysis/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_analysis_legacy(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["analysis"], path)


@app.api_route("/curriculum/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_curriculum_legacy(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["curriculum"], path)


@app.api_route("/pedagogy/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_pedagogy_legacy(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["pedagogy"], path)


@app.api_route("/quiz/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_quiz_legacy(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["quiz"], path)


@app.api_route("/renderer/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_renderer_legacy(
    request: Request,
    path: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
):
    return await _proxy_request(request, SERVICES["renderer"], path)

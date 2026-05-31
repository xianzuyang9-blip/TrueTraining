"""
API Gateway - Main Application Entry Point.

The API Gateway routes requests to the appropriate services and orchestrates
the full document-to-training pipeline.
"""

from __future__ import annotations
import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from shared.middleware.rate_limit import setup_rate_limiting
from shared.middleware.tenant import TenantMiddleware, get_tenant_id, get_user_id
from shared.middleware.correlation import CorrelationIdMiddleware
from shared.http import ResilientHttpClient, CircuitBreakerError
from typing import Optional

_log_level = os.getenv("LOG_LEVEL", "INFO")
logging.basicConfig(
    level=logging.getLevelName(_log_level),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(os.getenv("SERVICE_NAME", "api-gateway"))

# Service URLs (from environment variables)
SERVICES = {
    "auth": os.getenv("AUTH_SERVICE_URL", "http://auth-service:8001"),
    "workspace": os.getenv("WORKSPACE_SERVICE_URL", "http://workspace-service:8002"),
    "ingestion": os.getenv("INGESTION_SERVICE_URL", "http://ingestion-service:8003"),
    "analysis": os.getenv("ANALYSIS_ENGINE_URL", "http://analysis-engine:8004"),
    "governance": os.getenv("GOVERNANCE_SERVICE_URL", "http://governance-service:8005"),
    "notification": os.getenv("NOTIFICATION_SERVICE_URL", "http://notification-service:8006"),
    "curriculum": os.getenv("CURRICULUM_ENGINE_URL", "http://curriculum-engine:8007"),
    "pedagogy": os.getenv("PEDAGOGY_ENGINE_URL", "http://pedagogy-engine:8008"),
    "quiz": os.getenv("QUIZ_ENGINE_URL", "http://quiz-engine:8009"),
    "renderer": os.getenv("MODULE_RENDERER_URL", "http://module-renderer:8010"),
    "pipeline": os.getenv("PIPELINE_ORCHESTRATOR_URL", "http://pipeline-orchestrator:8011"),
    "presence": os.getenv("PRESENCE_SERVICE_URL", "http://presence-service:8012"),
    "learner": os.getenv("LEARNER_PORTAL_URL", "http://learner-portal:8013"),
}

# Trusted CORS origins — set CORS_ALLOWED_ORIGINS env var as a comma-separated list.
# Falls back to localhost dev origins only. Never use "*" with allow_credentials=True.
_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

_http_client: Optional[ResilientHttpClient] = None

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
    title=f"True Training — {os.getenv('SERVICE_NAME', 'api-gateway')}",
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

# =============================================================
# Health Check
# =============================================================

@app.get("/health")
async def health():
    return {"status": "ok", "service": os.getenv("SERVICE_NAME", "api-gateway")}

# =============================================================
# Pipeline Orchestration Endpoint
# =============================================================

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
        raise HTTPException(status_code=400, detail="document_id is required")

    headers = {
        "X-Tenant-ID": str(tenant_id),
        "Authorization": request.headers.get("Authorization", ""),
        "X-Correlation-ID": request.headers.get("X-Correlation-ID", ""),
    }

    if not _http_client:
        raise HTTPException(status_code=503, detail="Service unavailable")

    async def _call_service(url: str, json_body: dict, step_name: str) -> dict:
        for attempt in range(3):
            try:
                resp = await _http_client.post(url, json=json_body, headers=headers)
                if resp.status_code == 201:
                    return resp.json()
                text = resp.text[:200] if resp.content else ""
                logger.warning("%s returned %d (attempt %d): %s", step_name, resp.status_code, attempt + 1, text)
            except CircuitBreakerError as e:
                logger.error("%s circuit breaker open: %s", step_name, e)
                raise HTTPException(status_code=503, detail=f"{step_name} service unavailable (circuit breaker open)")
            except (httpx.HTTPError, asyncio.TimeoutError) as e:
                logger.warning("%s failed (attempt %d): %s", step_name, attempt + 1, e)
            if attempt < 2:
                await asyncio.sleep(2 ** attempt)
        raise HTTPException(status_code=502, detail=f"{step_name} failed after 3 retries")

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
        {"curriculum_id": curriculum_id, "lesson_set_id": lesson_set_id, "quiz_set_id": quiz_set_id, "source_document": f"document-{document_id}", "format": "json"},
        "Package assembly",
    )
    package_id = package_data["id"]
    logger.info("Training package assembled: %s", package_id)

    return {
        "pipeline_id": analysis_id,
        "status": "completed",
        "analysis_id": analysis_id,
        "curriculum_id": curriculum_id,
        "lesson_set_id": lesson_set_id,
        "quiz_set_id": quiz_set_id,
        "training_package_id": package_id,
        "download_url": f"{SERVICES['renderer']}/packages/{package_id}/download",
    }

# =============================================================
# Proxy Routes (for direct service access)
# =============================================================

@app.api_route("/auth/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_auth(request: Request, path: str):
    return await _proxy_request(request, SERVICES["auth"], f"auth/{path}")

@app.api_route("/api/v1/auth/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_auth_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["auth"], f"auth/{path}")

@app.api_route("/api/v1/workspace/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_workspace_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["workspace"], path)

@app.api_route("/api/v1/ingestion/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_ingestion_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["ingestion"], path)

@app.api_route("/api/v1/analysis/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_analysis_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["analysis"], path)

@app.api_route("/api/v1/curriculum/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_curriculum_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["curriculum"], path)

@app.api_route("/api/v1/pedagogy/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_pedagogy_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["pedagogy"], path)

@app.api_route("/api/v1/quiz/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_quiz_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["quiz"], path)

@app.api_route("/api/v1/renderer/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_renderer_v1(request: Request, path: str):
    return await _proxy_request(request, SERVICES["renderer"], path)

@app.api_route("/ingestion/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_ingestion(request: Request, path: str):
    return await _proxy_request(request, SERVICES["ingestion"], path)

@app.api_route("/analysis/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_analysis(request: Request, path: str):
    return await _proxy_request(request, SERVICES["analysis"], path)

@app.api_route("/curriculum/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_curriculum(request: Request, path: str):
    return await _proxy_request(request, SERVICES["curriculum"], path)

@app.api_route("/pedagogy/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_pedagogy(request: Request, path: str):
    return await _proxy_request(request, SERVICES["pedagogy"], path)

@app.api_route("/quiz/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_quiz(request: Request, path: str):
    return await _proxy_request(request, SERVICES["quiz"], path)

@app.api_route("/renderer/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_renderer(request: Request, path: str):
    return await _proxy_request(request, SERVICES["renderer"], path)

async def _proxy_request(request: Request, service_url: str, path: str):
    """Proxy request to backend service with retry logic, circuit breaker, and safe header forwarding."""
    _STRIPPED_HEADERS = {
        "host", "content-length", "connection", "keep-alive",
        "proxy-authorization", "proxy-authenticate", "te", "trailers",
        "upgrade", "transfer-encoding",
    }
    if not _http_client:
        raise HTTPException(status_code=503, detail="Service unavailable")

    url = f"{service_url}/{path}"
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in _STRIPPED_HEADERS
    }
    try:
        response = await _http_client.request(
            method=request.method,
            url=url,
            headers=headers,
            content=await request.body(),
            params=request.query_params,
        )
        return JSONResponse(
            status_code=response.status_code,
            content=response.json() if response.content else {},
            headers=dict(response.headers),
        )
    except CircuitBreakerError as e:
        logger.warning("Circuit breaker open for service %s: %s", service_url, e)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable (circuit breaker open)")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Service unavailable: {str(e)}")

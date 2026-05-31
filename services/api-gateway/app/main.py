"""
API Gateway - Main Application Entry Point.

The API Gateway routes requests to the appropriate services and orchestrates
the full document-to-training pipeline.
"""

from __future__ import annotations
import logging
import os
from contextlib import asynccontextmanager
from typing import Dict, Any

import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from shared.middleware.tenant import TenantMiddleware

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
}

# Trusted CORS origins — set CORS_ALLOWED_ORIGINS env var as a comma-separated list.
# Falls back to localhost dev origins only. Never use "*" with allow_credentials=True.
_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("%s starting up", os.getenv("SERVICE_NAME"))
    yield
    logger.info("%s shut down", os.getenv("SERVICE_NAME"))

app = FastAPI(
    title=f"True Training — {os.getenv('SERVICE_NAME', 'api-gateway')}",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,  # fix: was ["*"] — invalid with allow_credentials=True
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(TenantMiddleware)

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
):
    """
    Orchestrate the full document-to-training pipeline.

    Request body:
    {
        "document_id": "uuid",
        "target_audience": "general",
        "duration_hours": 8
    }

    Response:
    {
        "pipeline_id": "uuid",
        "status": "completed",
        "training_package_id": "uuid",
        "download_url": "/packages/{id}/download"
    }
    """
    body = await request.json()
    document_id = body.get("document_id")
    target_audience = body.get("target_audience", "general")
    duration_hours = body.get("duration_hours")

    if not document_id:
        raise HTTPException(status_code=400, detail="document_id is required")

    tenant_id = request.headers.get("X-Tenant-Id")
    headers = {"X-Tenant-Id": tenant_id} if tenant_id else {}

    # Step 1: Trigger Analysis
    logger.info("Step 1: Triggering analysis for document %s", document_id)
    async with httpx.AsyncClient() as client:
        analysis_response = await client.post(
            f"{SERVICES['analysis']}/analyses",
            json={
                "document_id": document_id,
                "agents": ["summarizer", "concept_mapper", "quiz_generator"],
                "target_audience": target_audience,
            },
            headers=headers,
        )

    if analysis_response.status_code != 201:
        raise HTTPException(status_code=502, detail=f"Analysis failed: {analysis_response.text}")

    analysis_data = analysis_response.json()
    analysis_id = analysis_data["id"]
    logger.info("Analysis completed: %s", analysis_id)

    # Step 2: Generate Curriculum
    logger.info("Step 2: Generating curriculum from analysis %s", analysis_id)
    async with httpx.AsyncClient() as client:
        curriculum_response = await client.post(
            f"{SERVICES['curriculum']}/curricula",
            json={
                "source_analysis_id": analysis_id,
                "target_audience": target_audience,
                "duration_hours": duration_hours,
            },
            headers=headers,
        )

    if curriculum_response.status_code != 201:
        raise HTTPException(status_code=502, detail=f"Curriculum generation failed: {curriculum_response.text}")

    curriculum_data = curriculum_response.json()
    curriculum_id = curriculum_data["id"]
    logger.info("Curriculum generated: %s", curriculum_id)

    # Step 3: Generate Lessons
    logger.info("Step 3: Generating lessons from curriculum %s", curriculum_id)
    async with httpx.AsyncClient() as client:
        lessons_response = await client.post(
            f"{SERVICES['pedagogy']}/lessons",
            json={"curriculum_id": curriculum_id},
            headers=headers,
        )

    if lessons_response.status_code != 201:
        raise HTTPException(status_code=502, detail=f"Lesson generation failed: {lessons_response.text}")

    lessons_data = lessons_response.json()
    lesson_set_id = lessons_data["id"]
    logger.info("Lessons generated: %s", lesson_set_id)

    # Step 4: Generate Quizzes
    logger.info("Step 4: Generating quizzes from lessons %s", lesson_set_id)
    async with httpx.AsyncClient() as client:
        quizzes_response = await client.post(
            f"{SERVICES['quiz']}/quizzes",
            json={"lesson_set_id": lesson_set_id},
            headers=headers,
        )

    if quizzes_response.status_code != 201:
        raise HTTPException(status_code=502, detail=f"Quiz generation failed: {quizzes_response.text}")

    quizzes_data = quizzes_response.json()
    quiz_set_id = quizzes_data["id"]
    logger.info("Quizzes generated: %s", quiz_set_id)

    # Step 5: Assemble Training Package
    logger.info("Step 5: Assembling training package")
    async with httpx.AsyncClient() as client:
        package_response = await client.post(
            f"{SERVICES['renderer']}/packages",
            json={
                "curriculum_id": curriculum_id,
                "lesson_set_id": lesson_set_id,
                "quiz_set_id": quiz_set_id,
                "source_document": f"document-{document_id}",
                "format": "json",
            },
            headers=headers,  # fix: was missing — X-Tenant-Id was dropped on renderer call
        )

    if package_response.status_code != 201:
        raise HTTPException(status_code=502, detail=f"Package assembly failed: {package_response.text}")

    package_data = package_response.json()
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
    """Proxy request to backend service, forwarding all original headers."""
    async with httpx.AsyncClient() as client:
        url = f"{service_url}/{path}"
        headers = {
            key: value
            for key, value in request.headers.items()
            if key.lower() not in ["host", "content-length"]
        }
        try:
            response = await client.request(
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
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"Service unavailable: {str(e)}")

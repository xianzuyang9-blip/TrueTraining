from __future__ import annotations
import logging, os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .routes.health import router as health_router
from .routes.analyses import router as analyses_router
from .routes.sse import stream_pipeline_status
from shared.lifespan import create_lifespan
from shared.middleware.tenant import TenantMiddleware
from shared.middleware.correlation import CorrelationIdMiddleware

logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO"), format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(os.getenv("SERVICE_NAME","service"))

_raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080")
ALLOWED_ORIGINS: list[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app = FastAPI(title=f"True Training — {os.getenv('SERVICE_NAME','analysis-engine')}", version="0.1.0", lifespan=create_lifespan("analysis-engine"))
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TenantMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router)
app.include_router(analyses_router)

@app.get("/analyses/{analysis_id}/stream", tags=["streaming"])
async def analysis_stream(analysis_id: uuid.UUID, tenant_id: uuid.UUID = Depends(get_tenant_id), db: AsyncSession = Depends(get_tenant_db)):
    """Stream real-time analysis status updates via SSE."""
    return await stream_pipeline_status(analysis_id, tenant_id, db)

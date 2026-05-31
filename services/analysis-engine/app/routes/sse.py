"""
Server-Sent Events (SSE) for real-time pipeline status updates.

Usage:
    @app.get("/pipeline/{id}/stream")
    async def stream_pipeline(id: uuid.UUID):
        return await stream_pipeline_status(id)
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import AsyncGenerator

from fastapi import Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from ..models.analysis import Analysis

logger = logging.getLogger(__name__)


async def stream_pipeline_status(
    pipeline_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
) -> StreamingResponse:
    """
    Stream real-time pipeline status updates via SSE.

    A fresh DB session is acquired per poll iteration so we do not hold a
    connection-pool slot open across long asyncio.sleep() pauses (up to 10 min
    total). The session is released immediately after each query.

    Emits events:
    - status: Pipeline status changed
    - error: Error occurred
    - complete: Pipeline completed
    """

    async def generate() -> AsyncGenerator[str, None]:
        last_status = None
        poll_count = 0
        max_polls = 120  # 10 minutes at 5-second intervals

        while poll_count < max_polls:
            try:
                # Acquire a fresh session for each poll — never hold one open
                # across sleep() calls as that starves the connection pool.
                async for db in get_db(tenant_id):
                    result = await db.execute(
                        select(Analysis).where(
                            Analysis.id == pipeline_id,
                            Analysis.tenant_id == tenant_id,
                        )
                    )
                    analysis = result.scalar_one_or_none()

                if not analysis:
                    yield f"event: error\ndata: {json.dumps({'detail': 'Pipeline not found'})}\n\n"
                    break

                current_status = analysis.status

                if current_status != last_status:
                    event_data = {
                        "id": str(analysis.id),
                        "status": current_status,
                        "agents_used": analysis.agents_used,
                        "input_tokens": analysis.input_tokens,
                        "output_tokens": analysis.output_tokens,
                        "error_message": analysis.error_message,
                        "created_at": analysis.created_at.isoformat(),
                        "updated_at": analysis.updated_at.isoformat(),
                    }
                    yield f"event: status\ndata: {json.dumps(event_data)}\n\n"
                    last_status = current_status

                if current_status in ("completed", "failed", "partial"):
                    yield f"event: complete\ndata: {json.dumps({'status': current_status})}\n\n"
                    break

                await asyncio.sleep(5)
                poll_count += 1

            except asyncio.CancelledError:
                logger.info("SSE stream cancelled for pipeline %s", pipeline_id)
                break
            except Exception as e:
                logger.error("SSE stream error for pipeline %s: %s", pipeline_id, e)
                yield f"event: error\ndata: {json.dumps({'detail': str(e)})}\n\n"
                break

        if poll_count >= max_polls:
            yield f"event: error\ndata: {json.dumps({'detail': 'Stream timeout after 10 minutes'})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

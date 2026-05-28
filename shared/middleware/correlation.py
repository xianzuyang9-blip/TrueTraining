"""
shared/middleware/correlation.py

Correlation ID middleware — ADR-007 criterion 4.

Extracts X-Correlation-ID from the incoming request (or generates
a new UUID), stores it on request.state.correlation_id, and adds
it to the response headers.

All downstream event publishes and log entries can read
request.state.correlation_id to propagate the trace.
"""

from __future__ import annotations

import uuid
import logging

from fastapi import Request, Response, Depends
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, header_name: str = "X-Correlation-ID"):
        super().__init__(app)
        self.header_name = header_name

    async def dispatch(self, request: Request, call_next):
        correlation_id = request.headers.get(self.header_name)
        if correlation_id:
            try:
                uuid.UUID(correlation_id)
            except ValueError:
                logger.warning("Invalid %s header value: %s — generating new correlation ID", self.header_name, correlation_id)
                correlation_id = None
        if not correlation_id:
            correlation_id = str(uuid.uuid4())
        request.state.correlation_id = uuid.UUID(correlation_id)
        response: Response = await call_next(request)
        response.headers[self.header_name] = str(correlation_id)
        return response


def get_correlation_id(request: Request) -> uuid.UUID | None:
    """FastAPI dependency: returns correlation_id from request state, or None."""
    return getattr(request.state, "correlation_id", None)
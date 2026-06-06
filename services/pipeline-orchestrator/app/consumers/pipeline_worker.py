"""
services/pipeline-orchestrator/app/consumers/pipeline_worker.py

feat(P2-B): Pipeline worker — the missing consumer for tt:pipeline stream.

This worker is the core of the pipeline-orchestrator service. It subscribes
to the tt:pipeline Redis stream, receives PipelineStartedEvents published by
POST /pipeline/run, and drives the full 5-step generation sequence:

  Step 1 — Analysis    POST {ANALYSIS_ENGINE_URL}/analyses
  Step 2 — Curriculum  POST {CURRICULUM_ENGINE_URL}/curricula
  Step 3 — Lessons     POST {PEDAGOGY_ENGINE_URL}/lessons
  Step 4 — Quizzes     POST {QUIZ_ENGINE_URL}/quizzes
  Step 5 — Packaging   POST {MODULE_RENDERER_URL}/packages

Each step:
  - Sets step_statuses[step] = 'running' in PipelineRun before the call.
  - Makes the HTTP call with a configurable timeout.
  - On success: sets step_statuses[step] = 'completed', records provenance.
  - On failure: sets step_statuses[step] = 'failed', sets run.status =
    'failed', stops the pipeline. Message is NOT acked so Redis redelivers.
  - On full completion: sets run.status = 'completed', acks the message.

The worker follows the AuditConsumer pattern from governance-service:
  a class with start()/stop() that manages asyncio Tasks, started from
  the custom pipeline_lifespan in main.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import httpx
from sqlalchemy import select, update

import shared.db.session as _db_session_module
from shared.events.bus import EventBus
from ..models.pipeline import PipelineRun
from ..provenance import ProvenanceRecord, ProvenanceTracker

logger = logging.getLogger(__name__)

# ── Stream / consumer-group config ───────────────────────────────────────────
_STREAM   = "tt:pipeline"
_GROUP    = "pipeline-worker"
_CONSUMER = "pipeline-worker-1"

# ── Downstream service base URLs (docker-compose defaults) ───────────────────
_ANALYSIS_URL   = os.getenv("ANALYSIS_ENGINE_URL",   "http://analysis-engine:8004")
_CURRICULUM_URL = os.getenv("CURRICULUM_ENGINE_URL", "http://curriculum-engine:8007")
_PEDAGOGY_URL   = os.getenv("PEDAGOGY_ENGINE_URL",   "http://pedagogy-engine:8008")
_QUIZ_URL       = os.getenv("QUIZ_ENGINE_URL",       "http://quiz-engine:8009")
_RENDERER_URL   = os.getenv("MODULE_RENDERER_URL",   "http://module-renderer:8010")

# Per-step HTTP timeout in seconds. Generation steps can be slow with a
# real LLM — 120s is conservative; tune per-environment as needed.
_STEP_TIMEOUT = float(os.getenv("PIPELINE_STEP_TIMEOUT_SECONDS", "120"))

# ── Step definitions ─────────────────────────────────────────────────────────
# Each tuple: (step_key, http_url, artifact_type)
# step_key matches the keys in PipelineRun.step_statuses / _DEFAULT_STEP_STATUSES.
_STEPS: list[Tuple[str, str, str]] = [
    ("analysis",   f"{_ANALYSIS_URL}/analyses",         "analysis"),
    ("curriculum", f"{_CURRICULUM_URL}/curricula",       "curriculum"),
    ("lessons",    f"{_PEDAGOGY_URL}/lessons",           "lesson_set"),
    ("quizzes",    f"{_QUIZ_URL}/quizzes",               "quiz_set"),
    ("packaging",  f"{_RENDERER_URL}/packages",          "package"),
]


class PipelineWorker:
    """Consumes PipelineStartedEvents and drives the generation pipeline.

    Usage (from pipeline_lifespan in main.py):
        worker = PipelineWorker(bus)
        await worker.start()
        ...
        await worker.stop()
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._consume())
        logger.info("PipelineWorker started — listening on %s/%s", _STREAM, _GROUP)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("PipelineWorker stopped")

    # ── Main consume loop ─────────────────────────────────────────────────────

    async def _consume(self) -> None:
        # Dereference session factory at call time — init_db() will have run
        # by the time lifespan starts this worker.
        session_factory = _db_session_module._session_factory
        if session_factory is None:
            logger.error("PipelineWorker: DB session factory not initialised — worker cannot start")
            return

        try:
            async for msg_id, data in self._bus.subscribe(_STREAM, _GROUP, _CONSUMER):
                await self._handle_message(session_factory, msg_id, data)
        except asyncio.CancelledError:
            logger.info("PipelineWorker consume loop cancelled")
            raise
        except Exception:
            logger.exception("PipelineWorker consume loop crashed — worker will not restart automatically")

    # ── Message handler ───────────────────────────────────────────────────────

    async def _handle_message(
        self,
        session_factory,
        msg_id: str,
        data: Dict[str, Any],
    ) -> None:
        event_type = data.get("event_type", "")

        # Ack and skip anything that isn't a PipelineStartedEvent. This
        # keeps the PEL clean if unrelated events land on this stream.
        if event_type != "pipeline.started":
            await self._bus.ack(_STREAM, _GROUP, msg_id)
            return

        # Parse payload.
        try:
            payload_raw = data.get("payload", "{}")
            payload: Dict[str, Any] = (
                json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
            )
            pipeline_id      = uuid.UUID(payload["pipeline_id"])
            document_id      = uuid.UUID(payload["document_id"])
            generation_run_id = uuid.UUID(payload["generation_run_id"])
            tenant_id        = uuid.UUID(data["tenant_id"])
            target_audience  = payload.get("target_audience", "general")
            duration_hours   = payload.get("duration_hours")
        except (KeyError, ValueError):
            logger.exception("PipelineWorker: malformed PipelineStartedEvent payload — acking and skipping: %s", data)
            await self._bus.ack(_STREAM, _GROUP, msg_id)
            return

        logger.info(
            "PipelineWorker: starting run pipeline_id=%s document_id=%s tenant_id=%s",
            pipeline_id, document_id, tenant_id,
        )

        # Drive the 5-step pipeline. Each step updates step_statuses in DB.
        success = await self._run_pipeline(
            session_factory=session_factory,
            pipeline_id=pipeline_id,
            document_id=document_id,
            generation_run_id=generation_run_id,
            tenant_id=tenant_id,
            target_audience=target_audience,
            duration_hours=duration_hours,
        )

        if success:
            # Ack only after a clean pipeline completion and DB commit.
            await self._bus.ack(_STREAM, _GROUP, msg_id)
            logger.info("PipelineWorker: pipeline_id=%s completed ✔", pipeline_id)
        else:
            # Do NOT ack on failure — Redis will redeliver after PEL timeout.
            # The run is already marked 'failed' in the DB so a redelivery
            # will be a no-op once idempotency checks are added (P4 work).
            # For now log loudly so operators are aware.
            logger.error(
                "PipelineWorker: pipeline_id=%s FAILED — message NOT acked, will be redelivered",
                pipeline_id,
            )

    # ── Pipeline orchestration ────────────────────────────────────────────────

    async def _run_pipeline(
        self,
        session_factory,
        pipeline_id: uuid.UUID,
        document_id: uuid.UUID,
        generation_run_id: uuid.UUID,
        tenant_id: uuid.UUID,
        target_audience: str,
        duration_hours: Optional[int],
    ) -> bool:
        """
        Drive the 5-step generation sequence.
        Returns True on full completion, False on any step failure.
        """
        # Carry artifact IDs forward through the chain so each step can
        # reference the output of the previous one.
        context: Dict[str, Any] = {
            "document_id":       str(document_id),
            "generation_run_id": str(generation_run_id),
            "target_audience":   target_audience,
            "duration_hours":    duration_hours,
            "tenant_id":         str(tenant_id),
            # Filled in as each step completes:
            "analysis_id":    None,
            "curriculum_id":  None,
            "lesson_set_id":  None,
            "quiz_set_id":    None,
            "package_id":     None,
        }

        async with httpx.AsyncClient(timeout=_STEP_TIMEOUT) as client:
            for step_key, step_url, artifact_type in _STEPS:
                ok, artifact_id = await self._run_step(
                    session_factory=session_factory,
                    client=client,
                    pipeline_id=pipeline_id,
                    generation_run_id=generation_run_id,
                    tenant_id=tenant_id,
                    step_key=step_key,
                    step_url=step_url,
                    artifact_type=artifact_type,
                    context=context,
                )
                if not ok:
                    # Mark the overall run as failed.
                    await self._set_run_status(session_factory, pipeline_id, "failed")
                    return False

                # Store artifact ID for downstream steps.
                context[f"{artifact_type}_id"] = str(artifact_id)

        # All 5 steps succeeded.
        await self._set_run_status(session_factory, pipeline_id, "completed")
        return True

    async def _run_step(
        self,
        session_factory,
        client: httpx.AsyncClient,
        pipeline_id: uuid.UUID,
        generation_run_id: uuid.UUID,
        tenant_id: uuid.UUID,
        step_key: str,
        step_url: str,
        artifact_type: str,
        context: Dict[str, Any],
    ) -> Tuple[bool, Optional[uuid.UUID]]:
        """
        Execute a single pipeline step.
        Returns (success, artifact_id).
        """
        # 1. Mark step as running.
        await self._update_step_status(session_factory, pipeline_id, step_key, "running")
        logger.info("PipelineWorker: step=%s RUNNING pipeline_id=%s", step_key, pipeline_id)

        # 2. Build the request body for this step.
        body = self._build_step_body(step_key, context)

        # 3. Call the downstream service.
        try:
            resp = await client.post(
                step_url,
                json=body,
                headers={
                    "X-Tenant-ID": str(tenant_id),
                    "Content-Type": "application/json",
                },
            )
            resp.raise_for_status()
            result = resp.json()
        except httpx.TimeoutException:
            logger.error(
                "PipelineWorker: step=%s TIMEOUT after %ss — pipeline_id=%s",
                step_key, _STEP_TIMEOUT, pipeline_id,
            )
            await self._update_step_status(session_factory, pipeline_id, step_key, "failed")
            return False, None
        except httpx.HTTPStatusError as exc:
            logger.error(
                "PipelineWorker: step=%s HTTP %s from %s — pipeline_id=%s — body: %s",
                step_key, exc.response.status_code, step_url, pipeline_id, exc.response.text[:500],
            )
            await self._update_step_status(session_factory, pipeline_id, step_key, "failed")
            return False, None
        except Exception:
            logger.exception(
                "PipelineWorker: step=%s unexpected error — pipeline_id=%s",
                step_key, pipeline_id,
            )
            await self._update_step_status(session_factory, pipeline_id, step_key, "failed")
            return False, None

        # 4. Extract artifact ID from response.
        artifact_id = self._extract_artifact_id(step_key, result)
        if artifact_id is None:
            logger.error(
                "PipelineWorker: step=%s response missing artifact ID — pipeline_id=%s — response: %s",
                step_key, pipeline_id, str(result)[:500],
            )
            await self._update_step_status(session_factory, pipeline_id, step_key, "failed")
            return False, None

        # 5. Mark step completed and record provenance.
        await self._update_step_status(session_factory, pipeline_id, step_key, "completed")

        await self._record_provenance(
            session_factory=session_factory,
            artifact_id=artifact_id,
            artifact_type=artifact_type,
            source_id=pipeline_id,
            source_type="pipeline_run",
            generation_run_id=generation_run_id,
            tenant_id=tenant_id,
            step_key=step_key,
        )

        logger.info(
            "PipelineWorker: step=%s COMPLETED artifact_id=%s pipeline_id=%s",
            step_key, artifact_id, pipeline_id,
        )
        return True, artifact_id

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _build_step_body(step_key: str, context: Dict[str, Any]) -> Dict[str, Any]:
        """Build the POST body for each generation step.

        Each downstream service receives the IDs it needs to fetch upstream
        results and the shared generation context (audience, duration).
        As those services gain real LLM integration (P4-B) they will use
        these IDs to fetch the upstream artefact and build their prompts.
        """
        base = {
            "tenant_id":         context["tenant_id"],
            "generation_run_id": context["generation_run_id"],
            "target_audience":   context["target_audience"],
            "duration_hours":    context["duration_hours"],
        }
        if step_key == "analysis":
            return {**base, "document_id": context["document_id"]}
        if step_key == "curriculum":
            return {**base, "source_analysis_id": context["analysis_id"], "document_id": context["document_id"]}
        if step_key == "lessons":
            return {**base, "curriculum_id": context["curriculum_id"]}
        if step_key == "quizzes":
            return {**base, "curriculum_id": context["curriculum_id"]}
        if step_key == "packaging":
            return {
                **base,
                "curriculum_id":  context["curriculum_id"],
                "lesson_set_id":  context["lesson_set_id"],
                "quiz_set_id":    context["quiz_set_id"],
            }
        return base

    @staticmethod
    def _extract_artifact_id(step_key: str, result: Dict[str, Any]) -> Optional[uuid.UUID]:
        """Extract the generated artifact's UUID from a step response.

        Each generation service returns the new artifact's ID under a
        service-specific key. We try the most specific key first, then
        fall back to 'id' which is the standard Pydantic response field.
        """
        key_candidates = {
            "analysis":   ["analysis_id",   "id"],
            "curriculum": ["curriculum_id",  "id"],
            "lessons":    ["lesson_set_id",  "id"],
            "quizzes":    ["quiz_set_id",    "id"],
            "packaging":  ["package_id",     "id"],
        }
        for key in key_candidates.get(step_key, ["id"]):
            val = result.get(key)
            if val is not None:
                try:
                    return uuid.UUID(str(val))
                except (ValueError, AttributeError):
                    continue
        return None

    async def _update_step_status(
        self,
        session_factory,
        pipeline_id: uuid.UUID,
        step_key: str,
        step_status: str,
    ) -> None:
        """Merge a single step key into the step_statuses JSONB column.

        Uses a targeted Postgres JSONB merge rather than a full replace so
        concurrent updates to other step keys are not overwritten.
        """
        try:
            async with session_factory() as session:
                stmt = (
                    update(PipelineRun)
                    .where(PipelineRun.id == pipeline_id)
                    .values(
                        step_statuses=PipelineRun.step_statuses.op("||")(  # JSONB merge operator
                            json.dumps({step_key: step_status})
                        )
                    )
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            logger.exception(
                "PipelineWorker: failed to update step_statuses step=%s status=%s pipeline_id=%s",
                step_key, step_status, pipeline_id,
            )

    async def _set_run_status(
        self,
        session_factory,
        pipeline_id: uuid.UUID,
        status: str,
    ) -> None:
        """Update the top-level PipelineRun.status field."""
        try:
            async with session_factory() as session:
                stmt = (
                    update(PipelineRun)
                    .where(PipelineRun.id == pipeline_id)
                    .values(status=status)
                )
                await session.execute(stmt)
                await session.commit()
                logger.info("PipelineWorker: pipeline_id=%s status set to '%s'", pipeline_id, status)
        except Exception:
            logger.exception(
                "PipelineWorker: failed to set run status=%s pipeline_id=%s",
                status, pipeline_id,
            )

    async def _record_provenance(
        self,
        session_factory,
        artifact_id: uuid.UUID,
        artifact_type: str,
        source_id: uuid.UUID,
        source_type: str,
        generation_run_id: uuid.UUID,
        tenant_id: uuid.UUID,
        step_key: str,
    ) -> None:
        """Record a ProvenanceRecord for the completed step artifact."""
        try:
            async with session_factory() as session:
                record = ProvenanceRecord(
                    artifact_id=artifact_id,
                    artifact_type=artifact_type,
                    source_id=source_id,
                    source_type=source_type,
                    generation_run_id=generation_run_id,
                    model_used="pipeline-worker-v1",
                    prompt_version="pipeline-v1",
                    tenant_id=tenant_id,
                    metadata={"step": step_key},
                )
                await ProvenanceTracker.record_db(session, record)
                await session.commit()
        except Exception:
            # Provenance failure is logged but does not fail the step —
            # the artifact was generated successfully; only the audit trail
            # is missing. This is the least-bad tradeoff for now.
            logger.exception(
                "PipelineWorker: failed to record provenance for step=%s artifact_id=%s",
                step_key, artifact_id,
            )

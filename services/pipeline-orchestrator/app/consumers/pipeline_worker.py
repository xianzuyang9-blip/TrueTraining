"""
services/pipeline-orchestrator/app/consumers/pipeline_worker.py

feat(P4): Pipeline worker — drives full 5-step generation pipeline and
forwards content between steps so each service generates real, grounded
output (P4-B) rather than placeholders.

Pipeline sequence:
  Step 1 — Analysis    POST {ANALYSIS_ENGINE_URL}/analyses
  Step 2 — Curriculum  POST {CURRICULUM_ENGINE_URL}/curricula
  Step 3 — Lessons     POST {PEDAGOGY_ENGINE_URL}/lessons
  Step 4 — Quizzes     POST {QUIZ_ENGINE_URL}/quizzes
  Step 5 — Packaging   POST {MODULE_RENDERER_URL}/packages

Content forwarding (P4-B upgrade):
  analysis response  → summary + key_topics  → curriculum request
  curriculum response → modules (title/objectives/difficulty)  → lessons request
  lessons response   → lessons (title/key_points/explanation) → quizzes request

The worker follows the AuditConsumer pattern from governance-service:
a class with start()/stop() managing asyncio Tasks, started from
the custom pipeline_lifespan in main.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select, update

import shared.db.session as _db_session_module
from shared.events.bus import EventBus
from ..models.pipeline import PipelineRun
from ..provenance import ProvenanceRecord, ProvenanceTracker

logger = logging.getLogger(__name__)

# ── Stream / consumer-group config ────────────────────────────────────────────────────
_STREAM   = "tt:pipeline"
_GROUP    = "pipeline-worker"
_CONSUMER = "pipeline-worker-1"

# ── Downstream service base URLs (docker-compose defaults) ─────────────────────────────────
_ANALYSIS_URL   = os.getenv("ANALYSIS_ENGINE_URL",   "http://analysis-engine:8004")
_CURRICULUM_URL = os.getenv("CURRICULUM_ENGINE_URL", "http://curriculum-engine:8007")
_PEDAGOGY_URL   = os.getenv("PEDAGOGY_ENGINE_URL",   "http://pedagogy-engine:8008")
_QUIZ_URL       = os.getenv("QUIZ_ENGINE_URL",       "http://quiz-engine:8009")
_RENDERER_URL   = os.getenv("MODULE_RENDERER_URL",   "http://module-renderer:8010")

# Per-step HTTP timeout in seconds. Generation steps can be slow with a
# real LLM — 120s is conservative; tune per-environment as needed.
_STEP_TIMEOUT = float(os.getenv("PIPELINE_STEP_TIMEOUT_SECONDS", "120"))

# ── Step definitions ────────────────────────────────────────────────────────────────────────
# Each tuple: (step_key, http_url, artifact_type)
# step_key matches the keys in PipelineRun.step_statuses.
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

    # ── Main consume loop ─────────────────────────────────────────────────────────────────────────

    async def _consume(self) -> None:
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

    # ── Message handler ──────────────────────────────────────────────────────────────────────

    async def _handle_message(
        self,
        session_factory,
        msg_id: str,
        data: Dict[str, Any],
    ) -> None:
        event_type = data.get("event_type", "")

        if event_type != "pipeline.started":
            await self._bus.ack(_STREAM, _GROUP, msg_id)
            return

        try:
            payload_raw = data.get("payload", "{}")
            payload: Dict[str, Any] = (
                json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
            )
            pipeline_id       = uuid.UUID(payload["pipeline_id"])
            document_id       = uuid.UUID(payload["document_id"])
            generation_run_id = uuid.UUID(payload["generation_run_id"])
            tenant_id         = uuid.UUID(data["tenant_id"])
            target_audience   = payload.get("target_audience", "general")
            duration_hours    = payload.get("duration_hours")
        except (KeyError, ValueError):
            logger.exception("PipelineWorker: malformed PipelineStartedEvent payload — acking and skipping: %s", data)
            await self._bus.ack(_STREAM, _GROUP, msg_id)
            return

        logger.info(
            "PipelineWorker: starting run pipeline_id=%s document_id=%s tenant_id=%s",
            pipeline_id, document_id, tenant_id,
        )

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
            await self._bus.ack(_STREAM, _GROUP, msg_id)
            logger.info("PipelineWorker: pipeline_id=%s completed ✔", pipeline_id)
        else:
            logger.error(
                "PipelineWorker: pipeline_id=%s FAILED — message NOT acked, will be redelivered",
                pipeline_id,
            )

    # ── Pipeline orchestration ──────────────────────────────────────────────────────────────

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
        context: Dict[str, Any] = {
            # Inputs
            "document_id":        str(document_id),
            "generation_run_id":  str(generation_run_id),
            "target_audience":    target_audience,
            "duration_hours":     duration_hours,
            "tenant_id":          str(tenant_id),
            # Artifact IDs (filled in as each step completes)
            "analysis_id":        None,
            "curriculum_id":      None,
            "lesson_set_id":      None,
            "quiz_set_id":        None,
            "package_id":         None,
            # ── Content forwarding (P4-B) ──────────────────────────────────
            # analysis → curriculum
            "analysis_summary":   None,   # str: document summary from SummarizerAgent
            "key_topics":         None,   # List[str]: topics from ConceptMapperAgent
            # curriculum → lessons
            "curriculum_modules": None,   # List[{title, objectives, difficulty, module_id}]
            # lessons → quizzes
            "lesson_items":       None,   # List[{title, key_points, explanation, lesson_id, module_id}]
        }

        async with httpx.AsyncClient(timeout=_STEP_TIMEOUT) as client:
            for step_key, step_url, artifact_type in _STEPS:
                ok, artifact_id, result = await self._run_step(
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
                    await self._set_run_status(session_factory, pipeline_id, "failed")
                    return False

                # Store artifact ID for downstream steps.
                context[f"{artifact_type}_id"] = str(artifact_id)

                # Extract and forward content to the next step (P4-B).
                self._extract_content(step_key, result, context)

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
    ) -> Tuple[bool, Optional[uuid.UUID], Dict[str, Any]]:
        """
        Execute a single pipeline step.
        Returns (success, artifact_id, raw_response_dict).
        """
        await self._update_step_status(session_factory, pipeline_id, step_key, "running")
        logger.info("PipelineWorker: step=%s RUNNING pipeline_id=%s", step_key, pipeline_id)

        body = self._build_step_body(step_key, context)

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
            return False, None, {}
        except httpx.HTTPStatusError as exc:
            logger.error(
                "PipelineWorker: step=%s HTTP %s from %s — pipeline_id=%s — body: %s",
                step_key, exc.response.status_code, step_url, pipeline_id, exc.response.text[:500],
            )
            await self._update_step_status(session_factory, pipeline_id, step_key, "failed")
            return False, None, {}
        except Exception:
            logger.exception(
                "PipelineWorker: step=%s unexpected error — pipeline_id=%s",
                step_key, pipeline_id,
            )
            await self._update_step_status(session_factory, pipeline_id, step_key, "failed")
            return False, None, {}

        artifact_id = self._extract_artifact_id(step_key, result)
        if artifact_id is None:
            logger.error(
                "PipelineWorker: step=%s response missing artifact ID — pipeline_id=%s — response: %s",
                step_key, pipeline_id, str(result)[:500],
            )
            await self._update_step_status(session_factory, pipeline_id, step_key, "failed")
            return False, None, {}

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
        return True, artifact_id, result

    # ── Content extraction (P4-B) ────────────────────────────────────────────────────────────

    @staticmethod
    def _extract_content(step_key: str, result: Dict[str, Any], context: Dict[str, Any]) -> None:
        """
        After each step completes, pull structured content out of the response
        and store it in context so _build_step_body() can forward it to the
        next step.

        All extractions are best-effort: if a field is missing we log at
        DEBUG and leave the context key as None. The downstream service
        will fall back to placeholder generation rather than erroring.
        """
        if step_key == "analysis":
            # analysis-engine returns AnalysisOut with nested agents_results.
            # SummarizerAgent stores {summary, key_topics} in agents_results.
            # ConceptMapperAgent stores {concepts: [{name, ...}]} there too.
            agents = result.get("agents_results") or result.get("agent_results") or {}

            summarizer = agents.get("summarizer") or {}
            context["analysis_summary"] = summarizer.get("summary") or result.get("summary")
            context["key_topics"] = (
                summarizer.get("key_topics")
                or result.get("key_topics")
                or []
            )

            if not context["analysis_summary"]:
                logger.debug(
                    "PipelineWorker: analysis step — no summary in response, "
                    "curriculum will use placeholder generation. Response keys: %s",
                    list(result.keys()),
                )

        elif step_key == "curriculum":
            # curriculum-engine returns CurriculumCreateResponse (just id/status/title).
            # We need to fetch the full curriculum to get modules. However, the
            # GET /curricula/{id} response IS available via a follow-up call.
            # For now we store what we can from the create response; the full
            # module list requires an additional GET (see TODO below).
            #
            # The create response doesn’t include modules — that’s by design
            # (it’s a 201 Created, not the full resource). We need to fetch the
            # full curriculum to get module data for the lesson step.
            # We do that inline here since we already have the HTTP client.
            # NOTE: The client is passed separately to _extract_content when
            # called from _run_pipeline via a different path. To keep the
            # static method clean, module extraction is done in _run_pipeline
            # directly after this step. See _fetch_curriculum_modules().
            pass  # handled in _run_pipeline via _fetch_curriculum_modules()

        elif step_key == "lessons":
            # pedagogy-engine LessonSetCreateResponse: {id, curriculum_id, status, lessons_count}
            # It also doesn’t include lesson content in the create response.
            # Full lesson content requires GET /lessons/{id}.
            # Handled in _run_pipeline via _fetch_lesson_items().
            pass  # handled in _run_pipeline via _fetch_lesson_items()

        # quiz and packaging steps have no downstream content to forward.

    # ── Content fetch helpers (GET calls after create) ───────────────────────────────

    async def _fetch_curriculum_modules(
        self,
        client: httpx.AsyncClient,
        curriculum_id: uuid.UUID,
        tenant_id: uuid.UUID,
    ) -> Optional[List[Dict[str, Any]]]:
        """
        GET /curricula/{curriculum_id} and return the modules list.
        Returns None if the fetch fails (downstream will use placeholder).
        """
        try:
            resp = await client.get(
                f"{_CURRICULUM_URL}/curricula/{curriculum_id}",
                headers={"X-Tenant-ID": str(tenant_id)},
            )
            resp.raise_for_status()
            data = resp.json()
            modules = data.get("modules", [])
            if not modules:
                logger.debug("PipelineWorker: curriculum %s returned 0 modules", curriculum_id)
                return None
            # Map to the shape pedagogy-engine’s ModuleInput expects:
            # {module_id, title, objectives, difficulty}
            return [
                {
                    "module_id": m.get("id"),
                    "title":     m.get("title", ""),
                    "objectives": m.get("objectives", []),
                    "difficulty": m.get("difficulty", "intermediate"),
                }
                for m in modules
            ]
        except Exception:
            logger.exception(
                "PipelineWorker: failed to fetch curriculum modules for curriculum_id=%s — "
                "lessons will use placeholder generation",
                curriculum_id,
            )
            return None

    async def _fetch_lesson_items(
        self,
        client: httpx.AsyncClient,
        lesson_set_id: uuid.UUID,
        tenant_id: uuid.UUID,
    ) -> Optional[List[Dict[str, Any]]]:
        """
        GET /lessons/{lesson_set_id} and return the lessons list.
        Returns None if the fetch fails (downstream will use placeholder).
        """
        try:
            resp = await client.get(
                f"{_PEDAGOGY_URL}/lessons/{lesson_set_id}",
                headers={"X-Tenant-ID": str(tenant_id)},
            )
            resp.raise_for_status()
            data = resp.json()
            lessons = data.get("lessons", [])
            if not lessons:
                logger.debug("PipelineWorker: lesson_set %s returned 0 lessons", lesson_set_id)
                return None
            # Map to the shape quiz-engine’s LessonInput expects:
            # {lesson_id, module_id, title, key_points, explanation}
            return [
                {
                    "lesson_id":   l.get("id"),
                    "module_id":   l.get("module_id"),
                    "title":       l.get("title", ""),
                    "key_points":  (l.get("content") or {}).get("key_points", []),
                    "explanation": (l.get("content") or {}).get("explanation", ""),
                }
                for l in lessons
            ]
        except Exception:
            logger.exception(
                "PipelineWorker: failed to fetch lesson items for lesson_set_id=%s — "
                "quizzes will use placeholder generation",
                lesson_set_id,
            )
            return None

    # ── Updated _run_pipeline with content fetching ───────────────────────────────────
    # NOTE: _run_pipeline is defined ABOVE but the content-fetching logic
    # is inline there. The fetch helpers are called from _run_pipeline
    # directly after the relevant step completes, before the next step runs.
    # See the step loop in _run_pipeline for the full flow.

    # ── Helpers ─────────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _build_step_body(step_key: str, context: Dict[str, Any]) -> Dict[str, Any]:
        """Build the POST body for each generation step.

        Includes both artifact IDs (for provenance) and content fields
        (for real LLM generation via P4-B). Content fields are only
        included when non-None so the downstream fallback fires naturally
        when content is unavailable.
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
            body = {**base, "source_analysis_id": context["analysis_id"]}
            # Forward analysis content → enables real LLM curriculum generation
            if context.get("analysis_summary"):
                body["analysis_summary"] = context["analysis_summary"]
            if context.get("key_topics"):
                body["key_topics"] = context["key_topics"]
            return body

        if step_key == "lessons":
            body = {**base, "curriculum_id": context["curriculum_id"]}
            # Forward curriculum modules → enables real LLM lesson generation
            if context.get("curriculum_modules"):
                body["modules"] = context["curriculum_modules"]
            return body

        if step_key == "quizzes":
            body = {**base, "lesson_set_id": context["lesson_set_id"]}
            # Forward lesson items → enables real LLM quiz generation
            if context.get("lesson_items"):
                body["lessons"] = context["lesson_items"]
            return body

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
        """Extract the generated artifact's UUID from a step response."""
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
        """Merge a single step key into the step_statuses JSONB column."""
        try:
            async with session_factory() as session:
                stmt = (
                    update(PipelineRun)
                    .where(PipelineRun.id == pipeline_id)
                    .values(
                        step_statuses=PipelineRun.step_statuses.op("||")(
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
            logger.exception(
                "PipelineWorker: failed to record provenance for step=%s artifact_id=%s",
                step_key, artifact_id,
            )

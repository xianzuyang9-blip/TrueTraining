"""
Provenance Tracker - Tracks the source-to-artifact chain for all generated content.

This module provides:
1. Provenance recording (source → analysis → curriculum → lesson → quiz → package)
2. Prompt versioning and tracking
3. Generation run metadata
4. Audit trail construction
"""

import uuid
import warnings
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models.pipeline import GenerationMetricsORM, ProvenanceRecordORM


class ProvenanceRecord(BaseModel):
    """
    Records the complete provenance chain for a generated artifact.
    """
    artifact_id: uuid.UUID
    artifact_type: str
    source_id: Optional[uuid.UUID] = None
    source_type: Optional[str] = None
    generation_run_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    model_used: str
    prompt_version: str
    parameters: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    tenant_id: uuid.UUID
    metadata: Dict[str, Any] = Field(default_factory=dict)


class PromptRegistry:
    """
    Central registry for all prompts used in generation.
    Ensures versioning and reproducibility.
    """

    _prompts: Dict[str, Dict[str, str]] = {}

    @classmethod
    def register(cls, name: str, version: str, prompt: str):
        """Register a new prompt version."""
        if name not in cls._prompts:
            cls._prompts[name] = {}
        cls._prompts[name][version] = prompt

    @classmethod
    def get(cls, name: str, version: str) -> str:
        """Get a prompt by name and version."""
        if name not in cls._prompts:
            raise ValueError(f"Prompt '{name}' not found")
        if version not in cls._prompts[name]:
            raise ValueError(f"Version '{version}' not found for prompt '{name}'")
        return cls._prompts[name][version]

    @classmethod
    def list_versions(cls, name: str) -> list:
        """List all versions of a prompt."""
        if name not in cls._prompts:
            return []
        return list(cls._prompts[name].keys())


# Register default prompts
PromptRegistry.register(
    "analysis",
    "v1",
    """
Analyze the following document content and extract:
1. Key concepts and their relationships
2. Learning objectives
3. Prerequisites
4. Difficulty level

Document content:
{content}
"""
)

PromptRegistry.register(
    "curriculum_generation",
    "v1",
    """
Create a curriculum structure from the analysis results.

Analysis:
{analysis}

Target audience: {target_audience}
Target duration: {duration_hours} hours

Output format: JSON with modules, objectives, and prerequisites.
"""
)

PromptRegistry.register(
    "lesson_generation",
    "v1",
    """
Generate a lesson from the module content.

Module:
{module}

Include:
- Explanation
- Examples
- Key points
- Visual aids (text-based)
"""
)

PromptRegistry.register(
    "quiz_generation",
    "v1",
    """
Generate assessment questions from the lesson content.

Lesson:
{lesson}

Requirements:
- Multiple choice questions
- Difficulty distribution: {difficulty_distribution}
- Include explanations for correct answers
"""
)


class GenerationMetrics(BaseModel):
    """
    Tracks metrics for each generation run.
    """
    run_id: uuid.UUID
    model_used: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    duration_ms: int
    success: bool
    error_message: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    tenant_id: Optional[uuid.UUID] = None


class ProvenanceTracker:
    """
    Tracks and retrieves provenance records.
    Supports both DB-backed and in-memory (deprecated) modes.
    """

    _records: Dict[uuid.UUID, ProvenanceRecord] = {}
    _metrics: Dict[uuid.UUID, GenerationMetrics] = {}

    @classmethod
    async def record_db(cls, session: AsyncSession, record: ProvenanceRecord) -> ProvenanceRecordORM:
        """Record a provenance record to the database."""
        orm = ProvenanceRecordORM(
            tenant_id=record.tenant_id,
            artifact_id=record.artifact_id,
            artifact_type=record.artifact_type,
            source_id=record.source_id,
            source_type=record.source_type,
            generation_run_id=record.generation_run_id,
            model_used=record.model_used,
            prompt_version=record.prompt_version,
            parameters=record.parameters,
            metadata_=record.metadata,
        )
        session.add(orm)
        await session.flush()
        return orm

    @classmethod
    async def get_chain_db(cls, session: AsyncSession, artifact_id: uuid.UUID) -> list[ProvenanceRecordORM]:
        """Get the complete provenance chain for an artifact from the database."""
        chain: list[ProvenanceRecordORM] = []
        current_id = artifact_id

        while current_id:
            stmt = select(ProvenanceRecordORM).where(ProvenanceRecordORM.artifact_id == current_id)
            result = await session.execute(stmt)
            record = result.scalar_one_or_none()
            if not record:
                break
            chain.append(record)
            current_id = record.source_id

        return chain

    @classmethod
    async def record_metrics_db(cls, session: AsyncSession, metrics: GenerationMetrics) -> GenerationMetricsORM:
        """Record generation metrics to the database."""
        orm = GenerationMetricsORM(
            tenant_id=metrics.tenant_id,
            run_id=metrics.run_id,
            model_used=metrics.model_used,
            tokens_in=metrics.tokens_in,
            tokens_out=metrics.tokens_out,
            cost_usd=metrics.cost_usd,
            duration_ms=metrics.duration_ms,
            success=metrics.success,
            error_message=metrics.error_message,
        )
        session.add(orm)
        await session.flush()
        return orm

    @classmethod
    def record(cls, record: ProvenanceRecord):
        """Record a new provenance record (in-memory, deprecated)."""
        warnings.warn(
            "ProvenanceTracker.record is deprecated, use record_db instead",
            DeprecationWarning,
            stacklevel=2,
        )
        cls._records[record.artifact_id] = record

    @classmethod
    def get(cls, artifact_id: uuid.UUID) -> Optional[ProvenanceRecord]:
        """Get a provenance record by artifact ID (in-memory, deprecated)."""
        warnings.warn(
            "ProvenanceTracker.get is deprecated, use get_chain_db instead",
            DeprecationWarning,
            stacklevel=2,
        )
        return cls._records.get(artifact_id)

    @classmethod
    def get_chain(cls, artifact_id: uuid.UUID) -> list:
        """Get the complete provenance chain for an artifact (in-memory, deprecated)."""
        warnings.warn(
            "ProvenanceTracker.get_chain is deprecated, use get_chain_db instead",
            DeprecationWarning,
            stacklevel=2,
        )
        chain = []
        current_id = artifact_id

        while current_id:
            record = cls._records.get(current_id)
            if not record:
                break
            chain.append(record)
            current_id = record.source_id

        return chain

    @classmethod
    def record_metrics(cls, metrics: GenerationMetrics):
        """Record generation metrics (in-memory, deprecated)."""
        warnings.warn(
            "ProvenanceTracker.record_metrics is deprecated, use record_metrics_db instead",
            DeprecationWarning,
            stacklevel=2,
        )
        cls._metrics[metrics.run_id] = metrics

    @classmethod
    def get_metrics(cls, run_id: uuid.UUID) -> Optional[GenerationMetrics]:
        """Get metrics for a generation run (in-memory, deprecated)."""
        warnings.warn(
            "ProvenanceTracker.get_metrics is deprecated, use DB queries instead",
            DeprecationWarning,
            stacklevel=2,
        )
        return cls._metrics.get(run_id)

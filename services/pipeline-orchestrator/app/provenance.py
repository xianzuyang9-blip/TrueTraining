"""
Provenance Tracker - Tracks the source-to-artifact chain for all generated content.

This module provides:
1. Provenance recording (source → analysis → curriculum → lesson → quiz → package)
2. Prompt versioning and tracking
3. Generation run metadata
4. Audit trail construction
"""

import uuid
from datetime import datetime
from typing import Dict, Any, Optional
from pydantic import BaseModel, Field

class ProvenanceRecord(BaseModel):
    """
    Records the complete provenance chain for a generated artifact.
    """
    artifact_id: uuid.UUID
    artifact_type: str  # "analysis", "curriculum", "lesson", "quiz", "package"
    source_id: Optional[uuid.UUID] = None  # The artifact this was generated from
    source_type: Optional[str] = None
    generation_run_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    model_used: str
    prompt_version: str
    parameters: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=datetime.utcnow)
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
    created_at: datetime = Field(default_factory=datetime.utcnow)

class ProvenanceTracker:
    """
    Tracks and retrieves provenance records.
    In production, this would use a database.
    """
    
    _records: Dict[uuid.UUID, ProvenanceRecord] = {}
    _metrics: Dict[uuid.UUID, GenerationMetrics] = {}
    
    @classmethod
    def record(cls, record: ProvenanceRecord):
        """Record a new provenance record."""
        cls._records[record.artifact_id] = record
    
    @classmethod
    def get(cls, artifact_id: uuid.UUID) -> Optional[ProvenanceRecord]:
        """Get a provenance record by artifact ID."""
        return cls._records.get(artifact_id)
    
    @classmethod
    def get_chain(cls, artifact_id: uuid.UUID) -> list:
        """Get the complete provenance chain for an artifact."""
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
        """Record generation metrics."""
        cls._metrics[metrics.run_id] = metrics
    
    @classmethod
    def get_metrics(cls, run_id: uuid.UUID) -> Optional[GenerationMetrics]:
        """Get metrics for a generation run."""
        return cls._metrics.get(run_id)
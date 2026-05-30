# ADR-008: Product Intent — Document-to-Interactive Training System

**Status:** Accepted
**Date:** 2026-05-24
**Amended:** 2026-05-25 (naming: Republic Package → Evidence Package)
**Deciders:** True Training Platform Team

---

## Context

TrueTraining currently has a well-structured distributed system consisting of:

- `ingestion-service` (document processing)
- `analysis-engine` (AI reasoning layer)
- `governance-service` (audit and compliance)
- `workspace-service` (multi-tenancy)
- Event-driven messaging (Redis Streams)

However, there is ambiguity between:

### Current System Behavior
A general AI orchestration + data processing platform.

### Intended Product Goal
A system that converts documents into **interactive training systems**.

This mismatch creates architectural drift risk, where services are well-designed but not aligned to a unified product outcome.

---

## Decision

TrueTraining is formally defined as:

> A multi-tenant SaaS platform that transforms arbitrary documents into structured, interactive training systems.

The system **MUST** treat every document as a curriculum source and produce a structured learning product.

---

## Canonical Pipeline

```
Document
  ↓
Ingestion Service (Chunking + Structuring)
  ↓
Analysis Engine (Semantic Understanding)
  ↓
Curriculum Engine (Structure Learning Path)
  ↓
Pedagogy Engine (Lesson Generation)
  ↓
Quiz Engine (Assessment Generation)
  ↓
Module Renderer (Export Format)
  ↓
Governance Service (Audit + Trace)
  ↓
Evidence Package (structured, auditable training artifact)
```

The **Pipeline Orchestrator** (see ADR-009) coordinates step sequencing, provenance tracking, and artifact assembly across this pipeline.

---

## System Definition

The system is **NOT**:
- A chatbot
- A summarization tool
- A generic AI backend
- A model training system

The system **IS**:
> A curriculum compilation engine that transforms knowledge into structured instruction systems.

---

## Core Output Artifact

The system produces an **Evidence Package** containing:

1. **Curriculum Structure**
   - Learning objectives
   - Topic hierarchy
   - Difficulty progression
   - Prerequisite mapping

2. **Lesson Modules**
   - Explanation content
   - Examples
   - Key concepts
   - Summary

3. **Assessments**
   - Quiz questions (MCQ + short answer)
   - Difficulty tagging
   - Answer validation rules

4. **Adaptive Feedback Loop**
   - If user fails → remedial explanation
   - If user passes → next module progression
   - Mastery tracking per concept

5. **Visualization Layer**
   - Diagrams as structured JSON (Mermaid-compatible)
   - Flowcharts / concept maps

6. **Export Layer — Evidence Package Format**
   - JSON export format containing:
     - curriculum
     - modules
     - quizzes
     - metadata
     - versioning
     - `tenant_id` support
     - presence attestation reference (if TruePresence is active — see ADR-012)

---

## Multi-Tenancy Requirement

All outputs **MUST** be:
- Tenant-isolated
- Fully scoped by `tenant_id`
- Traceable per execution context

No cross-tenant data leakage is permitted.

---

## Governance Requirement

Every transformation step **MUST** emit:
- Audit event
- Correlation trace ID
- Input/output snapshot
- Tenant association

Governance is part of execution, not optional logging.

---

## Consequences

### Positive
- Aligns system to a single coherent product vision
- Prevents architectural drift
- Clarifies responsibilities across services

### Negative
- Requires new services (curriculum, pedagogy, quiz engines)
- Requires refactoring analysis-engine responsibilities
- Increases initial complexity

---

## Required New Services

1. **curriculum-engine** — Converts raw knowledge → structured curriculum; sequences learning paths; generates learning objectives
2. **pedagogy-engine** — Turns explanations into teachable lessons; ensures clarity, scaffolding, progression
3. **quiz-engine** — Generates assessments from content; scoring rules; difficulty calibration
4. **module-renderer** — Converts curriculum → interactive format; produces JSON export; prepares Evidence Package
5. **pipeline-orchestrator** — Coordinates step sequencing across the full pipeline (see ADR-009)

All five services exist in the codebase as of 2026-05-25.

---

## Enforcement Rule

All new features must answer:

> "How does this contribute to document → training transformation?"

If it does not, it is out of scope.

---

## Definition of Done (Phase 1)

System is complete when:
- [ ] Documents can be ingested
- [ ] Curriculum is generated automatically
- [ ] Quizzes are produced per module
- [ ] Feedback loop logic exists
- [ ] Exportable Evidence Package is generated
- [ ] Governance audit trail is complete per ADR-004
- [ ] Full pipeline runs end-to-end via `make up`
- [ ] AI provider abstraction layer replaces placeholder providers per ADR-010

---

*Every architectural decision must be recorded in this registry before implementation begins.*

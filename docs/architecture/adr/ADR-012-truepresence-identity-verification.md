# ADR-012: TruePresence — Learner Identity Verification and Liveness Integrity

**Status:** Accepted
**Date:** 2026-05-25
**Amended:** 2026-05-25 (naming: Republic Package → Evidence Package)
**Deciders:** True Training Platform Team

---

## Context

TrueTraining produces structured, auditable training artifacts called Evidence Packages. Those packages are delivered to learners who complete assessments and receive certifications or compliance records. In regulated industries — healthcare, government workforce development, financial services, safety-critical operations — a training completion record is only legally and operationally meaningful if it can be attested that **the enrolled person** was the one who completed the training.

Without an integrity layer, the following attacks on training validity are trivially possible:

- A proxy learner completes the course on behalf of the enrolled person
- A bot or script auto-answers assessments
- Screen sharing allows a third party to answer in real time
- AI tools (including TrueTraining itself) answer quiz questions on the learner's behalf
- The learner steps away mid-session and someone else completes it

These are not edge cases in regulated industries — they are known fraud vectors that invalidate compliance certifications and expose the issuing organization to legal liability.

**TruePresence is not an AI feature. It is not a persona system. It is not part of content generation.** It is the integrity layer that makes a TrueTraining completion record legally attestable.

---

## Decision

A dedicated **`presence-service`** is introduced as a first-class service. It owns the full lifecycle of learner identity verification during a training session:

1. **Enrollment binding** — at course enrollment, capture a reference biometric (face embedding) for the learner
2. **Session-start verification** — confirm the person beginning the session matches the enrolled learner
3. **Continuous liveness monitoring** — periodically re-verify throughout the session; detect departure, substitution, or spoofing attempts
4. **Attestation record generation** — on session completion, emit a signed `PresenceVerifiedEvent` that the governance service records as part of the completion artifact
5. **Interruption handling** — if presence cannot be confirmed, emit `PresenceInterruptedEvent`; session is paused or flagged per tenant policy

**The presence-service has no dependency on any LLM, embedding model, or AI inference service.** Its technology stack is computer vision and biometric comparison, entirely separate from the training content pipeline.

---

## Capability Definitions

### Liveness Detection
Confirms a real human face is present in front of the camera — not a printed photograph, phone screen replay, or pre-recorded video. Implemented via:
- Blink detection and micro-movement analysis
- Depth cues (where hardware supports)
- Anti-spoofing challenge-response (e.g., brief head turn prompt)

**Phase 1 implementation:** `mediapipe` face mesh + blink/movement heuristics. No external API dependency.

### Identity Binding
Matches the live face to the enrolled learner's reference embedding. A cosine similarity threshold (configurable per tenant) determines a match. If below threshold, presence is not confirmed.

**Phase 1 implementation:** `deepface` or `face_recognition` library for embedding generation and comparison. Reference embeddings stored per-tenant, per-user in encrypted blob storage scoped by `tenant_id`.

### Behavioral Continuity
Verification is not a one-time gate at session start. The service re-verifies at configurable intervals (default: every 60 seconds) and on high-stakes events (quiz question presented, assessment submitted). A continuous presence score is maintained for the session.

### Anti-Spoofing
The service must reject:
- Static images (printed or displayed)
- Pre-recorded video replays
- Masked or obscured faces

Challenge-response prompts ("turn slightly left", "blink twice") provide the primary defence. Phase 2 may add depth sensing support for devices with structured light cameras.

---

## Attestation Artifact

On successful session completion, the presence-service produces a **Presence Attestation Record**:

```python
PresenceAttestationRecord(
    attestation_id:       uuid   # unique ID for this attestation
    session_id:           uuid   # training session this covers
    learner_id:           uuid   # enrolled learner
    tenant_id:            uuid   # tenant scope — mandatory
    evidence_package_id:  uuid   # Evidence Package that was completed
    verified_at_start:    datetime
    verified_at_end:      datetime
    verification_count:   int    # number of successful re-verifications during session
    interruption_count:   int    # number of presence interruptions (if any)
    interruption_details: list[InterruptionRecord]
    liveness_method:      str    # e.g. "mediapipe_blink_v1"
    identity_method:      str    # e.g. "deepface_cosine_v1"
    similarity_threshold: float  # threshold used for identity matching
    min_similarity_score: float  # lowest similarity score recorded during session
    avg_similarity_score: float  # average similarity score across all verifications
    attestation_hash:     str    # SHA-256 of the full record — tamper evidence
    issued_by:            str    # "presence-service"
)
```

This record is attached to the governance service's completion event, making the training completion **cryptographically linked** to a presence attestation. Regulated-industry auditors receive both the training record and the presence attestation as a single verifiable artifact.

---

## Event Schema

Two event types are defined in `shared/events/schema.py`:

### `PresenceVerifiedEvent` (`presence.session.verified`)
Emitted when a session completes with continuous presence confirmed throughout.

```python
Payload(
    session_id:           uuid
    learner_id:           uuid
    evidence_package_id:  uuid   # links to the Evidence Package completed
    attestation_id:       uuid   # links to full PresenceAttestationRecord
    verification_count:   int
    interruption_count:   int    # 0 for a clean session
    liveness_method:      str
    identity_method:      str
    avg_similarity_score: float
    duration_seconds:     int
)
```

### `PresenceInterruptedEvent` (`presence.session.interrupted`)
Emitted when presence cannot be confirmed during a session. Session is paused; tenant policy determines whether it can resume.

```python
Payload(
    session_id:          uuid
    learner_id:          uuid
    evidence_package_id: uuid
    interrupted_at:      datetime
    reason:              str   # "face_not_detected" | "identity_mismatch" | "liveness_failed" | "camera_unavailable"
    resumable:           bool  # per tenant policy
)
```

---

## Relationship to Governance (ADR-004)

The governance service is the authoritative record of what happened and on whose behalf. TruePresence adds a new dimension to that record: **not just what the AI decided, but whether the human was verifiably present when they received it.**

- `PresenceVerifiedEvent` is consumed by the governance service and stored alongside the `ANALYSIS_COMPLETED` and course completion events
- A completion record in the governance service that lacks a `PresenceVerifiedEvent` is flagged as `unattested` — valid for self-paced learning, flagged for compliance contexts
- Tenant policy controls whether `unattested` completions are accepted or rejected

This satisfies the ADR-004 requirement for explainability and auditability extending to the human layer, not just the AI layer.

---

## Relationship to Learner Experience (ADR-013)

The Evidence Package download and completion history surfaced to learners via the learner portal (ADR-013) **MUST** include the attestation status of each completion:

- `attested` — `PresenceVerifiedEvent` received and linked
- `unattested` — no presence attestation; valid per tenant policy
- `interrupted` — session was interrupted; tenant policy determines acceptance

Learners can download their `PresenceAttestationRecord` as part of their personal transcript export.

---

## Multi-Tenancy (ADR-005)

- All reference biometrics are stored encrypted, scoped strictly by `tenant_id`
- Cross-tenant biometric access is architecturally impossible — storage keys include `tenant_id` as a mandatory prefix
- Tenants configure their own presence policy: verification interval, similarity threshold, interruption handling, whether attestation is required for completion
- Biometric data is subject to tenant data deletion requests (GDPR/privacy compliance) — presence-service exposes a `DELETE /presence/learners/{learner_id}` endpoint for this purpose

---

## What TruePresence Is NOT

To be explicit, because this has been a source of confusion:

- **Not an AI persona system** — no LLMs, no generative models, no chat interfaces
- **Not part of content generation** — has zero dependency on ingestion, analysis, curriculum, or any TrueTraining pipeline stage
- **Not a proctoring surveillance system** — it does not record video, does not stream to a human proctor, does not store images of the learner beyond the reference embedding
- **Not a replacement for human invigilation in high-stakes certification** — it is a continuous automated presence signal, not a substitute for regulated exam proctoring where human oversight is legally required

---

## Architecture Position

```
TrueTraining Pipeline
  → Produces Evidence Package
        ↓
Delivery Layer (course player UI — see ADR-013)
  ├── TruePresence (presence-service)   ← runs alongside, not inside the pipeline
  └── Learner interactions + quiz answers
        ↓
Governance Service
  ├── AnalysisCompletedEvent
  ├── PresenceVerifiedEvent             ← links completion to attestation record
  └── Completion artifact (attested or unattested)
        ↓
Learner Portal (ADR-013)               ← learner views history, downloads artifacts
```

---

## Consequences

### Positive
- Training completions in regulated industries are legally attestable — not just logged
- This is a product differentiator: no generic LMS offers cryptographically linked presence attestation
- Biometric data never leaves the presence-service — clean trust boundary
- Tenant policy flexibility means the same service works for casual self-paced learning (attestation optional) and compliance certification (attestation required)

### Negative
- Requires camera access — learners without cameras or in environments where cameras are prohibited cannot use attested completion mode
- Biometric data storage carries GDPR and privacy compliance obligations
- Liveness detection accuracy varies by lighting conditions, device quality, and learner demographics — threshold tuning required per deployment

### Mitigations
- Camera-unavailable fallback: session completes as `unattested`; tenant policy determines acceptance
- Biometric deletion endpoint is mandatory, not optional
- Similarity threshold is tenant-configurable — regulated deployments set higher thresholds; general use sets lower
- Phase 2: third-party liveness API (e.g., AWS Rekognition, Azure Face) as a higher-accuracy option for high-stakes deployments

---

## Phase 1 Definition of Done

- [ ] `presence-service` directory scaffolded with FastAPI app
- [ ] Enrollment endpoint: `POST /presence/enroll` — captures and stores reference embedding
- [ ] Session-start endpoint: `POST /presence/sessions` — begins a monitored session
- [ ] Verification endpoint: `POST /presence/sessions/{session_id}/verify` — performs liveness + identity check
- [ ] Session-complete endpoint: `POST /presence/sessions/{session_id}/complete` — emits `PresenceVerifiedEvent`
- [ ] `PresenceVerifiedEvent` and `PresenceInterruptedEvent` present in `shared/events/schema.py`
- [ ] Governance service consumes `PresenceVerifiedEvent` and attaches attestation to completion record
- [ ] `mediapipe` + `deepface` dependencies in `presence-service/requirements.txt`
- [ ] Reference embeddings stored with `tenant_id`-scoped keys
- [ ] Biometric deletion endpoint implemented

---

## Alternatives Considered

**Third-party proctoring service (e.g., ProctorU, Honorlock):** Mature, regulated-industry-accepted. Rejected for Phase 1 — introduces an external dependency, data-sharing agreement requirement, and per-session cost. Viable as a Phase 2 option for high-stakes certification tiers.

**Password/PIN re-verification only:** Low friction but trivially bypassed by a proxy. Rejected — does not constitute presence attestation for compliance purposes.

**No presence verification:** Acceptable for general self-paced learning. Incompatible with the regulated-industry compliance use case that is TrueTraining's primary enterprise value proposition.

---

*Every architectural decision must be recorded in this registry before implementation begins.*

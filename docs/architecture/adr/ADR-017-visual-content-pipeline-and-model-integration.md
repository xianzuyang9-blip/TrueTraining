# ADR-017: Visual Content Pipeline and AI Model Integration

**Status:** Accepted  
**Date:** 2026-05-27  
**Deciders:** True Training Platform Team  

---

## Context

TrueTraining's goal is to produce training modules that look nothing like the SCORM-era output that dominates the LMS market today: stock photos, bullet lists, and end-of-module quizzes. The AI models available in 2026 make it possible to generate scene-appropriate images, short animated clips, consistent recurring characters, and voiceover narration — all from the customer's own source documents.

The design challenge is threefold:

1. **Quality** — generated visuals must look intentional and professionally produced, not like AI experiments
2. **Safety** — AI image and video models can hallucinate factual claims (wrong equipment controls, incorrect labels, unsafe procedures) — the pipeline must prevent factually incorrect visuals from being published as instructional content
3. **Modularity** — models will evolve rapidly; the pipeline must allow model substitution without rebuilding the agent chain

This ADR defines the agent architecture for the visual pipeline, the model selection rationale, the safety boundary, and the Visual Provider Abstraction Layer that enables model substitution.

---

## Decision

### Visual Pipeline Position

The visual pipeline executes **after** the CLA governance orchestrator has produced an approved `TrainingSpec` (ADR-014). The visual pipeline operates against the spec — it does not make content decisions. Every visual asset is traceable to a specific approved objective.

**The visual pipeline never calls the CLA.** If a visual asset cannot be created within the bounds of the approved spec, the Assembly Agent logs a `visual_gap` event and the module is published with a placeholder. Visual gaps are surfaced to the human reviewer (ADR-018) but do not block module publication.

### The Safety Boundary

**FLUX and video generation models are used for context, atmosphere, character, and scenario — not for factual instructional content.**

Specifically, generated visuals MUST NOT:
- Show equipment controls, labels, or indicators that claim to be accurate
- Depict procedural steps that could be followed as instructions
- Display text, numbers, or measurements as if they are correct values
- Represent legal, medical, or safety-critical information visually

This boundary is enforced by the **Accessibility + Safety Agent**, which classifies every generated image before it is passed to the Assembly Agent. Images that fail the safety check are replaced with a neutral placeholder and the failure is logged.

### Agent Pipeline

```
TrainingSpec (CLA-approved)
        ↓
Storyboard Agent
  Decides: which objectives need visual support
  Decides: what type of visual (scene / character / diagram / icon)
  Decides: which scenes require animation vs. static image
  Output: VisualPlan (list of VisualRequirements)
        ↓
Art Director Agent
  Writes FLUX prompts for each VisualRequirement
  Maintains character consistency via reference image IDs
  Specifies style, tone, diversity, accessibility requirements
  Output: PromptPlan (FLUX-ready prompts + reference assets)
        ↓
FLUX Agent
  Calls FLUX.2 [klein] via Visual Provider Abstraction Layer
  Generates scene stills
  Stores outputs as tenant-scoped visual assets
        ↓
Animation Agent  (optional — per VisualRequirement.animated flag)
  Animates FLUX stills into 3–5 second clips
  Calls video model via Visual Provider Abstraction Layer
        ↓
Narration Agent
  Generates voiceover script per scene from TrainingSpec objective text
  Calls TTS model via Audio Provider Abstraction Layer
  Produces timed narration tracks
        ↓
Talking Head Agent  (optional — per module config)
  Animates instructor character for delivery segments
  Binds to narration track for lip sync
        ↓
Accessibility + Safety Agent
  Checks: contrast ratios, caption presence, alt text
  Checks: does any image make a factual claim? (safety classifier)
  Flags: images that imply procedural steps or display factual data
  Replaces flagged images with neutral placeholders
        ↓
Assembly Agent
  Stitches: clips + narration + interactives into module sequence
  Applies: branching scenario logic from TrainingSpec
  Produces: module manifest (asset list + timing + interaction map)
        ↓
Publisher Agent
  Packages: xAPI-compliant PWA
  Registers: LRS endpoints
  Outputs: downloadable Evidence Package
```

### Character Consistency Strategy

At `TrainingSpec` creation time (before visual generation begins), the Art Director Agent generates **character reference sheets** for any recurring personas defined in the spec (e.g., "Maria the Supervisor", "James the Field Technician"). These are stored as tenant-scoped reference assets.

All subsequent FLUX prompts for scenes involving those characters include the reference image IDs, using FLUX.2 [klein]'s multi-reference capability. This produces a course where the same visual characters appear throughout — significantly more coherent than random scene generation.

### Visual Provider Abstraction Layer

Analogous to the AI provider abstraction in ADR-003, all visual model calls are routed through a **Visual Provider Abstraction Layer**. This layer:

- Accepts a standardised `VisualGenerationRequest` regardless of underlying model
- Routes to the configured provider (FLUX, Runway, Kling, Wan2.1, etc.)
- Returns a standardised `VisualGenerationResult` with asset URL, model used, generation metadata
- Logs every call to `audit_events` (governance requirement — ADR-004)

```python
class VisualGenerationRequest(BaseModel):
    prompt: str
    reference_image_ids: list[str] = []
    style_guidance: str = ""
    aspect_ratio: str = "16:9"
    quality: str = "standard"  # "draft" | "standard" | "high"
    animated: bool = False
    animation_duration_seconds: int = 4
    tenant_id: uuid.UUID
    spec_id: uuid.UUID
    objective_id: str  # traceability back to the approved objective

class VisualGenerationResult(BaseModel):
    asset_url: str
    model_used: str
    provider: str
    generation_id: str
    duration_ms: int
    cost_usd: float
    spec_id: uuid.UUID
    objective_id: str
```

### Model Selection

#### Image Generation

| Model | Use Case | License | Deployment |
|---|---|---|---|
| **FLUX.2 [klein] 4B Distilled** | Primary image generation | Apache 2.0 | Self-hosted or BFL API |
| FLUX.2 [klein] 9B Distilled | High-quality scenes (premium tier) | Non-commercial FLUX license | BFL API only — requires commercial license for SaaS |

**Default: FLUX.2 [klein] 4B Distilled.** The 9B variant's non-commercial license is incompatible with TrueTraining's commercial SaaS model unless a separate licensing agreement is in place with Black Forest Labs. The 4B variant is Apache 2.0 and commercially usable without restriction.

#### Video / Animation

| Model | Use Case | License | Deployment |
|---|---|---|---|
| **Wan2.1** | Scene animation, transitions | Apache 2.0 | Self-hosted |
| Kling 2.0 | Image-to-video, natural motion | Commercial API | Kling API |
| HunyuanVideo | High quality 5-second clips | Open weights | Self-hosted |
| Runway Gen-4 | Hero scenes, highest quality | Commercial API | Runway API |

**Default: Wan2.1** (Apache 2.0, self-hosted, no per-call cost). Kling and Runway are available as premium provider options via the Visual Provider Abstraction Layer.

#### Text-to-Speech / Narration

| Model | Use Case | License | Deployment |
|---|---|---|---|
| **Kokoro TTS** | Standard narration | Apache 2.0 | Self-hosted |
| ElevenLabs | Premium branded voices | Commercial API | ElevenLabs API |
| Cartesia | Low-latency streaming TTS | Commercial API | Cartesia API |

**Default: Kokoro TTS** (Apache 2.0, self-hosted). ElevenLabs and Cartesia available as premium options for tenants who want branded or custom voice personas.

#### Talking Head / Instructor Animation

| Model | Use Case | License |
|---|---|---|
| **Hedra** | Instructor character animation + lip sync | Commercial API |
| D-ID | Talking avatar generation | Commercial API |

Talking head generation is **optional per module configuration**. Not all modules require an animated instructor. When enabled, Hedra is the default.

### Output Format

**Default output: xAPI (Tin Can) + Progressive Web App (PWA).**

SCORM is supported as a compatibility export but is not the primary format. xAPI provides granular learner behaviour tracking (not just pass/fail), and PWA delivery works offline, on mobile, and in the field — which is the primary deployment context for TrueTraining's target industries.

### Implementation Phases

**Phase 1 (MVP visual layer):** FLUX stills + static layout. No animation, no video, no talking head. The output looks like a well-designed interactive document with contextually generated imagery.

**Phase 2:** Add Wan2.1 animation for key scenes. Add Kokoro TTS narration. Output begins to look like a produced micro-learning experience.

**Phase 3:** Add Hedra talking head for instructor delivery segments. Add branching scenario logic. Output is indistinguishable from a professionally produced training film — but generated entirely from the customer's source documents.

---

## Consequences

### Positive
- Character consistency across an entire course makes the output look produced, not generated
- Safety classifier prevents factually incorrect visuals from being published as instructional content
- Visual Provider Abstraction Layer allows model upgrades without rebuilding the agent chain
- Apache 2.0 defaults (FLUX 4B, Wan2.1, Kokoro) mean zero per-call cost in self-hosted deployments
- xAPI + PWA output positions TrueTraining ahead of SCORM-era LMS platforms

### Negative
- Full agent pipeline (8 agents) is complex to orchestrate and debug
- Phase 1 constraint (stills only) may disappoint customers who expect video immediately
- Safety classifier adds latency to the visual pipeline
- FLUX 9B's non-commercial license means premium quality requires a commercial licensing arrangement

### Mitigations
- Phase 1 output is still significantly better than stock photography — the value proposition holds
- Safety classifier runs in parallel with narration generation — not on the critical path
- FLUX 9B licensing is a commercial decision deferred to a later phase
- Visual Provider Abstraction Layer means Midjourney, Adobe Firefly, or any future model can be substituted without pipeline changes

---

## Alternatives Considered

**Stock photography library integration:** Eliminates hallucination risk but produces generic, contextually mismatched visuals. Rejected as the primary approach — defeats the "generated from your own documents" value proposition.

**FLUX 9B as default:** Better quality but non-commercial license is incompatible with SaaS without a licensing deal. Deferred to Phase 3 premium tier.

**Single unified model for image + video:** No current model does both at acceptable quality. Separate image and animation models are required.

---

*Every architectural decision must be recorded in this registry before implementation begins.*

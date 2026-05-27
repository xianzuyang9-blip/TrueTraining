# ADR-017: Visual Content Pipeline and Model Integration

**Status:** Proposed
**Date:** 2026-05-27
**Deciders:** True Training Platform Team

---

## Context

TrueTraining's pipeline (ADR-008) produces text-based training content: learning objectives, curriculum structures, lesson text, and quiz questions. The module-renderer (ADR-009) assembles these into an Evidence Package.

In enterprise training, text-only content is insufficient. Learners expect visual illustrations — diagrams of processes, character-based scenario images, contextual scene illustrations. Without visuals, training content has lower engagement and reduced pedagogical effectiveness for visual learners.

The platform needs a visual content generation capability that:

- Produces images aligned with the lesson content
- Maintains character consistency across a course (the same "person" in multiple scenes)
- Does not introduce licensing risk from the underlying image generation model
- Follows the same provider abstraction pattern (ADR-003) so models are swappable

---

## Decision

### 1. Visual Provider Abstraction Layer

A **Visual Provider Abstraction Layer** is introduced, analogous to the LLM provider abstraction (ADR-003). All image generation calls are routed through this layer.

**Interface contract:**

```python
class VisualProvider:
    def generate(self, prompt: str, options: VisualOptions) -> ImageResult:
        """Generate an image from a text prompt."""

    def generate_with_reference(self, prompt: str, reference_images: list[str], options: VisualOptions) -> ImageResult:
        """Generate an image using reference images for character/style consistency."""

ImageResult(
    image_id: str
    image_data: bytes
    format: Literal["png", "webp"]
    metadata: dict  # model, prompt hash, seed, dimensions
)
```

Provider selection is configurable per tenant or per deployment environment — not hardcoded in business logic.

### 2. Default Model: FLUX.1 [klein] 4B Distilled

**Model:** FLUX.1 [klein] 4B Distilled
**License:** Apache 2.0

This model is selected as the Phase 1 default because:

- Apache 2.0 license avoids the licensing concerns of the 9B variant (which requires a separate commercial license)
- 4B parameter size is deployable on consumer-grade GPUs and Ollama
- Distilled variant provides acceptable quality for training illustrations
- Open-weight model supports air-gapped enterprise deployments

### 3. Visual Pipeline Architecture

The visual content pipeline follows an agent-directed approach:

```
Art Director agent (LLM)
    ↓ analyzes lesson content and generates image prompts
Image generation (Visual Provider)
    ↓ generates images from prompts
Character consistency layer
    ↓ ensures recurring characters are visually consistent across scenes
Scene composition
    ↓ assembles images into lesson-ready visual assets
```

**Art Director agent:** An LLM-based agent that reads lesson content and produces structured image generation prompts. It determines:

- What to illustrate (key concepts, scenario moments, process steps)
- Style guidance (realistic, diagrammatic, illustrated)
- Character descriptions (for consistency across scenes)
- Composition directives (subject placement, background context)

**Character consistency:** Reference images from earlier in the course are passed to subsequent generation calls via `generate_with_reference`. This maintains visual identity of recurring characters without requiring a separate character model or LoRA training.

### 4. Phase 1: Static Image Generation Only

Phase 1 delivers static image generation. No video, no narration, no animation.

- Each lesson receives 1–3 supporting images based on Art Director analysis
- Images are embedded in the Evidence Package as `visual_assets`
- Character consistency is best-effort via reference image passing

### 5. Video Pipeline Deferred to Phase 2

Video generation (Wan2.1/Kling for video, Kokoro TTS for narration) is explicitly deferred to Phase 2. Phase 1 validates the visual pipeline contract and Art Director agent before adding video complexity.

---

## module-renderer Output Extension

The `module-renderer` (ADR-009) output is extended to include a `visual_assets` field:

```python
EvidencePackage(
    # ... existing fields ...
    visual_assets: list[VisualAsset](
        asset_id: str
        lesson_id: str
        image_id: str
        prompt: str  # the prompt that generated this image
        prompt_version: str  # PromptRegistry key
        model: str  # visual model used
        provider: str  # visual provider used
        character_refs: list[str]  # reference image IDs used for consistency
        metadata: dict
    )
)
```

This field is included in the `ProvenanceRecord` and audit-logged to governance-service (ADR-004).

---

## Consequences

### Positive
- Training content includes visual illustrations — higher engagement and pedagogical effectiveness
- Provider abstraction allows model swap without business logic changes
- FLUX.1 [klein] 4B Apache 2.0 license eliminates commercial licensing risk
- Art Director agent ensures images are content-aligned, not random
- Phase 1 scope is bounded — static images only, no video complexity

### Negative
- Image generation adds GPU requirements to the deployment stack
- FLUX.1 [klein] 4B quality is lower than larger models — may not satisfy all visual requirements
- Character consistency via reference images is approximate — not pixel-perfect identity preservation
- Visual pipeline adds latency to the overall compilation pipeline
- `module-renderer` output format changes — existing consumers must handle the new `visual_assets` field

### Mitigations
- GPU requirement is bounded: 4B model runs on 8GB VRAM (consumer-grade)
- Phase 2 supports larger models (FLUX.1 Dev, SDXL) via provider abstraction for tenants that need higher quality
- Character consistency is best-effort in Phase 1 — Phase 2 can introduce LoRA or IP-Adapter for stronger consistency
- Visual pipeline runs in parallel with text pipeline stages — does not add sequential latency
- `visual_assets` field is optional in the contract — consumers that don't need it can ignore it

---

## Alternatives Considered

**FLUX.1 9B (non-Apache license):** Higher quality. Rejected because the 9B variant's license requires a separate commercial agreement, creating legal risk and operational friction for enterprise deployments.

**Stable Diffusion XL:** Open-weight, well-established. Rejected because FLUX.1 [klein] 4B provides comparable quality at a smaller parameter count, reducing GPU requirements. SDXL remains available as a Phase 2 provider option.

**DALL-E 3 or Midjourney via API:** Highest quality, no local GPU needed. Rejected because API-based generation introduces per-call costs, rate limits, and cannot run in air-gapped environments. These are available as Phase 2 provider adapters for tenants that prefer managed services.

**No visual pipeline — text-only content:** Simplest. Rejected because text-only training content is insufficient for enterprise learners. Visuals are not a nice-to-have; they are a pedagogical requirement for effective training.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
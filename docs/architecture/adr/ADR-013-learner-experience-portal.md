# ADR-013: Learner Experience Portal — Completed Course History and Evidence Package Access

**Status:** Accepted
**Date:** 2026-05-25
**Deciders:** True Training Platform Team

---

## Context

TrueTraining's pipeline (ADR-008) produces Evidence Packages. TruePresence (ADR-012) attests that the right person completed them. The governance service (ADR-004) stores the authoritative audit trail.

None of this is useful to a learner if they have no way to:
- See what they have completed
- Download their Evidence Package
- Retrieve their presence attestation record
- Export a transcript for an employer, regulator, or professional body
- Understand what they still need to complete

The learner experience portal closes this gap. It is the **read-facing surface** of everything the platform has already produced — it generates nothing, it decides nothing, it is purely a presentation and retrieval layer over governance and pipeline data.

---

## Decision

A dedicated **`learner-portal`** service (or frontend module served by the API gateway) is introduced. It owns:

1. **Completion history** — a learner's full list of completed, in-progress, and not-started courses scoped to their tenant
2. **Evidence Package access** — download or view the structured Evidence Package produced for each completed course
3. **Attestation history** — presence attestation status for each completion, with downloadable `PresenceAttestationRecord` where applicable
4. **Transcript export** — a formatted, verifiable summary of all completions suitable for submission to a third party
5. **Progress dashboard** — current status of any in-progress pipeline runs or active course sessions

The learner portal is **read-only with respect to all platform data.** It does not write to the governance service, does not trigger pipeline runs, and does not modify any completion records.

---

## API Surface

All endpoints are tenant-scoped via `X-Tenant-ID` header and user-scoped via JWT claim `sub` (the learner's `user_id`). A learner can only retrieve their own records — cross-learner access is forbidden at the authorization layer.

### Completion History

```
GET /learner/completions
```

Returns a paginated list of the authenticated learner's course completions.

```json
{
  "completions": [
    {
      "completion_id":      "uuid",
      "evidence_package_id": "uuid",
      "course_title":       "string",
      "source_document_id": "uuid",
      "completed_at":       "datetime",
      "attestation_status": "attested | unattested | interrupted",
      "attestation_id":     "uuid | null",
      "score":              "float | null",
      "passed":             "bool"
    }
  ],
  "total": "int",
  "page": "int",
  "page_size": "int"
}
```

### Evidence Package Download

```
GET /learner/completions/{completion_id}/package
```

Returns the full Evidence Package JSON for the specified completion. The learner must own the completion. The package is fetched from the governance service's artifact store — it is never regenerated on request.

### Attestation Record Download

```
GET /learner/completions/{completion_id}/attestation
```

Returns the `PresenceAttestationRecord` for the specified completion. Returns `404` if the completion is `unattested`. Returns the full record including `attestation_hash` for tamper verification.

### Transcript Export

```
GET /learner/transcript
GET /learner/transcript?format=pdf
GET /learner/transcript?format=json
```

Returns a portable transcript containing all of the learner's completed courses within the tenant, their scores, pass/fail status, completion dates, and attestation status. The transcript itself is signed with a platform-issued hash so the recipient can verify it has not been tampered with.

**Phase 1:** JSON format only.
**Phase 2:** PDF rendering via a templating service.

### Progress Dashboard

```
GET /learner/progress
```

Returns:
- In-progress pipeline runs initiated for this learner
- Active course sessions (if TruePresence session is open)
- Enrolled courses not yet started

---

## Data Sources

The learner portal **does not own any data.** It reads from:

| Data | Source Service | How |
|---|---|---|
| Completion records | `governance-service` | Internal API call or shared DB read (tenant-scoped) |
| Evidence Package artifacts | `governance-service` artifact store | Presigned URL or direct fetch |
| Presence attestation records | `presence-service` | Internal API call |
| Pipeline run status | `pipeline-orchestrator` | `GET /runs/{run_id}/status` |
| Course metadata (title, description) | `workspace-service` | Internal API call |

The portal aggregates and presents this data — it never stores its own copy.

---

## Authorization Model

### Learner Role
- Can view and download their own completions, packages, attestations, and transcript
- Cannot view any other learner's records
- Cannot initiate pipeline runs
- Cannot modify any record

### Tenant Admin Role
- Can view completion records for all learners within their tenant
- Can export aggregate completion reports
- Cannot view biometric data or raw attestation records — those are learner-personal
- Cannot view records belonging to another tenant

### Platform Admin Role
- Can view all records across all tenants for support and audit purposes
- All platform admin accesses are logged to the governance service as `AUDIT_EVENT_RECORDED` events

All role checks are enforced by the API gateway's JWT validation layer (ADR-008 gateway responsibility). The learner portal trusts the JWT claims passed from the gateway and does not re-implement auth logic.

---

## Relationship to Governance (ADR-004)

The governance service is the canonical record store. The learner portal is a **view over that record** — it adds no new data and modifies nothing. This means:

- If the governance service is unavailable, the learner portal returns a graceful degraded state (cached last-known completions or a clear "records temporarily unavailable" message)
- The learner portal never becomes the source of truth for any completion record
- Any discrepancy between what the learner portal shows and what the governance service holds is always resolved in favor of the governance service

---

## Relationship to TruePresence (ADR-012)

Every completion record surfaced by the portal includes its attestation status:

- `attested` — `PresenceVerifiedEvent` received; `PresenceAttestationRecord` available for download
- `unattested` — no presence attestation on record; valid per tenant policy; no attestation download available
- `interrupted` — session was interrupted; completion may still be accepted per tenant policy; interruption details included

The attestation hash in the `PresenceAttestationRecord` allows a third party (employer, regulator) to verify the record independently without calling the platform API.

---

## Multi-Tenancy (ADR-005)

- All portal queries are scoped by `tenant_id` extracted from the JWT
- A learner authenticated against Tenant A cannot retrieve any record belonging to Tenant B — enforced at the query layer, not just the presentation layer
- Tenant admins see only their own tenant's learner records
- The transcript export is branded per tenant (tenant name, logo where configured) — it is a tenant-issued document, not a platform-issued document

---

## What the Portal Is NOT

- **Not a course player** — the portal shows completion history; it does not deliver the interactive training experience itself
- **Not a pipeline trigger** — learners cannot re-run analysis or regenerate an Evidence Package from the portal
- **Not an admin console** — course creation, document upload, and tenant management are out of scope
- **Not a messaging or notification surface** — notifications are handled by the notification-service; the portal shows records, not messages

---

## Events Consumed

The learner portal does not consume events directly. It queries services on demand. However, it may optionally subscribe to:

| Event | Purpose |
|---|---|
| `ANALYSIS_COMPLETED` | Invalidate cached progress state for a learner |
| `PRESENCE_SESSION_VERIFIED` | Update attestation status in the completion list |
| `PRESENCE_SESSION_INTERRUPTED` | Surface interruption warning in the progress dashboard |

Phase 1: no event subscription — pure on-demand queries.
Phase 2: Redis Streams subscription for real-time progress updates.

---

## Consequences

### Positive
- Learners have a direct, portable record of everything they have completed
- The transcript export makes TrueTraining completions submittable to third parties without platform involvement
- Attestation status in the completion list makes the compliance value of TruePresence visible to the learner
- Read-only design means the portal cannot corrupt any platform data

### Negative
- The portal aggregates data from four services — it has four upstream failure modes
- Transcript signing requires a platform key management strategy (Phase 2 concern)
- PDF transcript rendering is deferred to Phase 2 — JSON-only export may not satisfy all use cases

### Mitigations
- Graceful degradation per data source — a governance service outage does not crash the portal entirely
- Transcript hash provides tamper evidence even without PDF formatting
- Phase 2 PDF rendering is a pure rendering concern — it does not change the data model

---

## Phase 1 Definition of Done

- [ ] `GET /learner/completions` returns paginated completion history for the authenticated learner
- [ ] `GET /learner/completions/{completion_id}/package` returns the Evidence Package JSON
- [ ] `GET /learner/completions/{completion_id}/attestation` returns the attestation record or 404
- [ ] `GET /learner/transcript` returns a JSON transcript with all completions and a platform-issued hash
- [ ] `GET /learner/progress` returns in-progress pipeline runs and active sessions
- [ ] All endpoints enforce tenant isolation via `X-Tenant-ID` header
- [ ] All endpoints enforce learner-owns-record via JWT `sub` claim
- [ ] Tenant admin role can retrieve all learner completions within their tenant
- [ ] Governance service unavailability returns a graceful degraded response, not a 500

---

## Alternatives Considered

**Embed learner history in the workspace-service:** Rejected — the workspace-service owns tenant/org structure, not completion records. Mixing concerns would make the governance service's audit trail secondary to an operational data store.

**Expose governance service directly to learners:** Rejected — the governance service is an internal audit record system. Exposing it directly would require adding authentication and presentation logic to a service whose sole job is immutable event recording. A dedicated portal service maintains the separation.

**No portal — provide data export only via admin console:** Rejected — learners in regulated industries have a right to their own completion records. Requiring them to go through an admin to retrieve their own transcript is operationally unacceptable and potentially non-compliant with data portability requirements (GDPR Article 20).

---

*Every architectural decision must be recorded in this registry before implementation begins.*

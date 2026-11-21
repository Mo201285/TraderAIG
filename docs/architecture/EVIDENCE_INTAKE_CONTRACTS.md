# Evidence & Research Intake Contracts (P1/P2)

> **Date:** 2026-11-19
> **Goal:** Unify evidence/research intake contracts (internal and external, including n8n/webhooks/market-data sources) so ingestion is **governed, idempotent, provenance-rich, and fail-closed**, and never confers trade authority.

## 1. Current baseline

- **Evidence plane:** `research/evidence_plane.py` provides durable ingestion with idempotent de-duplication by `content_hash` (same payload → stored row, `is_new=False`), source kinds, classification (relevance/confidence/quality/markets/timeframes/regimes/hypothesis), monotonic trust ladder advancement (0..9), and read/summary APIs. External items start at external-evidence trust; internal ideas at level 0. All outputs carry `is_authorisation: False`.
- **Persistence/contracts:** `persistence.repositories_accounts.EvidenceRepository` (and related) enforce kinds/levels and storage; evidence items may carry `partner_id`, `market_data`, topic/headline/source URI/external id, etc.
- **API surfaces:** evidence intake/classify/trust/list/get endpoints; webhooks (macro/sentiment/ssrn/news/provider/referrals and others); research market-data intake/capture/analysis; research packages, queue, missions, sources/partners, REA ingestion/review flows.

## 2. Unified intake contract (target)

### 2.1 Common envelope (all intake channels)

| Field | Type | Required | Notes |
|---|---|---|---|
| `source_kind` | enum/string | yes | Known kind (`arxiv`,`ssrn`,`github`,`macro`,`market`,`news`,`sentiment`,`internal`, provider-specific as defined) |
| `external_id` | string | recommended | Source-native stable id (for traceability/dedup correlation) |
| `source_uri` | string | recommended | Canonical URL/reference |
| `content_hash` | string | recommended | Canonical digest of normalized payload; if omitted server computes from canonicalized `payload` |
| `payload` / normalized content | object/string | yes (or hash+refs) | Normalized matter; raw retained only as governed by policy |
| `observed_at` / `event_time` | timestamp/ISO8601 | recommended | When the fact/event occurred at source |
| `ingested_at` | timestamp | server-set | Server time of receipt |
| `source_version` | string | recommended | Feed/schema/provider version or revision |
| `freshness_ttl` / `expires_at` | duration/timestamp | optional | For time-sensitive signals |
| `provenance` | object | yes | `{channel, actor/integration_id, request_id/delivery_id, signature_verified?, partner_id?}` |
| `topic` / `headline` / `summary` | string | optional | Human/navigation fields |
| `markets` / `symbols` / `timeframes` / `regimes` | lists/strings | optional | Structured context (do not guess; omit if unknown) |
| `confidence` / `relevance` / `source_quality` | numbers (defined scale) | optional | Omitted ≠ zero; validated ranges |
| `hypothesis` / `notes` | string | optional | Interpretation, clearly non-authoritative |
| `market_data` | object | optional | Structured market snapshot/capture refs (typed, versioned) |

**Invariants:**
- **Idempotent:** duplicate deliveries (same canonical content/delivery id as defined per channel) must not create duplicate evidence/queue effects; return stored record + `is_new=false`/equivalent.
- **Provenance required:** every record traceable to source, channel, time, and verification state.
- **No fabricated values:** unknowns omitted/null; no invented confidence/regime/scope.
- **No authority:** intake never grants trading permission or bypasses governance/risk; trust ladder advancement is controlled/monotonic and auditable.

### 2.2 Channel-specific requirements

| Channel | Auth/trust boundary | Idempotency/replay | Notes |
|---|---|---|---|
| **n8n → TrederAIG API** | Authenticated service principal/token or signed HMAC, scoped permissions | `delivery_id`/`content_hash` + server-side dedup | n8n normalizes then posts to canonical endpoints only (no direct DB) |
| **External webhooks** | Provider signature/secret verification + timestamp tolerance | Provider event/delivery id stored & enforced | Reject invalid signature/replay; ack semantics explicit |
| **Market-data intake/capture** | Authorized integration/operator; source/venue identified | Capture ids/hashes; time/source/version recorded | Preserve raw-vs-normalized lineage where applicable |
| **Research packages/queue/missions** | Authorized actors; provenance links to evidence/observations | Stable ids, state-transition guards | Queue/missions reflect governed workflow, not auto-execution |

### 2.3 Trust & promotion
- Default trust by source class (internal idea vs external evidence) per evidence plane rules.
- Classification and **trust advancement are privileged operations** (authorized, audited), monotonic upward; downgrades handled via explicit supersession/quarantine records if needed (not silent mutation).
- Partner-attributed evidence requires registered/active partner identity.

### 2.4 Error semantics (fail closed)
- Invalid schema/kind, failed verification, unauthorized actor, or unresolvable provenance → reject (4xx) with no side effects.
- Duplicate/idempotent replay → success with existing record (no duplication).
- Partial/ambiguous data → store only verifiable fields; mark gaps explicitly.

## 3. Gaps & actions

| Area | Gap | Action | Priority |
|---|---|---|---|
| Contract formalization | Envelope/field semantics not uniformly enforced across all endpoints | Publish canonical schemas (OpenAPI/JSON schema) and validators per intake path | P1 |
| n8n integration path | Need governed, documented adapters | Define n8n workflows to normalize + call `/evidence/intake` (or dedicated signed ingestion endpoint) with idempotency/provenance | P1/P2 |
| Webhook verification parity | Verification/replay protection may vary by endpoint | Audit all webhook handlers for signature checks, timestamp windows, and delivery-id idempotency | P0/P1 |
| Trust/classify authorization | Sensitive mutations must be strictly controlled | Ensure classify/trust endpoints require appropriate entitlements and full audit | P1 |
| Freshness/version use | Not consistently applied downstream | Propagate `source_version`/freshness into research/decision context and expiry handling | P2 |

## 4. Acceptance criteria
- Every intake writes canonical, provenance-rich, idempotent records (or rejects fail-closed) with no direct DB writes from external systems.
- Webhook and integration channels are authenticated/verified and replay-safe.
- Trust ladder and classifications are governed, auditable, and non-authoritative for trading.
- n8n/external sources can integrate via documented, stable contracts aligned with the evidence plane.

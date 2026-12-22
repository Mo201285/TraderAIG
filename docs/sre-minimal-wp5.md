# WP-5 — Minimal SRE (shadow)

Approved 2026-12-22: «اعتمد حزمة SRE الدنيا ظلياً دون نشر أو إعادة تشغيل».
Shadow/measurement only — `live_effect: none` everywhere. No deploy, no
restart, no trading, no clearance/consent change. Merge/publish/restart
remain Mohamed's separate decisions.

## What was built

- `operations/sre.py` (pure stdlib):
  - Declared SLOs in user terms: intent→ack latency, reconciliation-break
    age, stale-data age, backend probe response, and **unknown-state
    orders = zero tolerance**.
  - Error-budget arithmetic: no observations → `insufficient_data`
    (never success); ≥75% consumed → `budget_low`; exhausted →
    `breached` and a **recommendation** of change freeze to governance.
    The module cannot freeze anything itself; reliability fixes exempt.
  - Deploy parity (Knight lesson): per-file SHA-256 manifest + env key
    **names only** (never values); verdict names missing / mismatched /
    extra files and keys separately (`parity_break`).
  - Recovery drill: backup → verify → restore into an **isolated**
    target (refuses a target inside the source tree), timed per phase,
    hashes via existing `operations/dr.py`.
  - Blameless postmortem completeness check with named missing fields.
- `tests/test_operations/test_sre_minimal.py`: budget breach/low/ok,
  insufficient-data honesty, parity drift naming, isolated timed drill,
  refusal inside source, postmortem fields.

## Acceptance mapping (plan §11.3 WP-5)

| Criterion | State |
|---|---|
| SLOs declared + error budget | Built; targets are proposals until Mohamed adopts them |
| Change freeze on exhausted budget as written rule | Rule written + recommendation computed; enforcement = governance decision, not code |
| Device↔cloud build/config parity check | Built (hash manifest compare); running it against live trees needs a separate read approval per tree |
| Timed isolated recovery restore with hashes | Built on `operations/dr.py`; drill proven in tests on synthetic state — a drill on real backup copies is a separate scheduled decision |
| Blameless postmortem per incident | Template validation built; adopting the practice is governance |

## Explicit limits

- SLO observations are not yet wired to live probes/logs; feeding real
  counts (probe timeouts, stale ages, reconciliation breaks, unknown
  orders) is the next shadow step and needs its own approval.
- RAM capacity (P0-1) is untouched by this package; SRE measurement will
  keep naming timeouts honestly (`timeout != down`) but cannot create
  memory. Mohamed's RAM/ProtonVPN/Chrome decision still gates G0.
- Nothing here opens trading, clearance, consent, or Algo Trading.

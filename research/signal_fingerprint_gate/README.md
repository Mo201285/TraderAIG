# Signal-fingerprint gate — versioned snapshot (2026-12-23)

Deposit approved by Mohamed 2026-12-23 19:34 EET for version documentation
only. No kill criterion, slot allocation, or other gate changes; no trading,
clearance, or consent. Shadow/research only, `live_effect: none`.

## Operational copy vs this snapshot — read before editing either

The **operational copy** the BrightFunded and next-month-competition
generation loops actually run lives in the Muse workspace at
`~/workspace/goals/traderaig-institutional-trading-platform/files/brightfunded-free-1k/production/`
alongside the sealed-card corpus (`batch-*-sealed-cards-*.json`) it scans.

This repository directory is a **hash-identical snapshot** of that copy at
deposit time (SHA-256 below). It is documentation/versioning, not the copy
the loops execute. **Any later edit to either copy requires syncing the
other in the same change** — silent drift between the two is exactly the
failure mode this gate exists to prevent in strategy cards.

| File | Bytes | SHA-256 at deposit |
|---|---:|---|
| `signal_fingerprint_gate.py` | 12,230 | `91f375cd90a3c05e2f3fcd6106fb4d605ebb899a01fa2e5405d883232fdf501e` |
| `test_signal_fingerprint_gate.py` | 7,479 | `8453f41905f7d7b751710fe796e7a178eaf1d50632d5fc3a7b96dae3d6bd3e98` |
| `signal-fingerprint-index-2026-12-22.json` | 7,388 | `f50f60f29b7e5c58be25d752b635aef6631c5e1cde0d4d775a0765d632555d61` |
| `signal-spec-duplication-audit-2026-12-22.md` | 7,101 | `f0841d97b3a73423bbe635eac0b2444906ab48366c43ebbd3b6c922041c3cc8f` |

## What the gate does

Before sealing, trial registration, or data extraction, a candidate card is
rejected (`REJECT_duplicate_signal`, exit 2) if either fingerprint matches
a prior sealed card/variant or another card in the same batch across slots:

1. **Full-spec fingerprint** — SHA-256 over the normalized specification
   as written (historical behaviour; the sealed index keeps these).
2. **Canonical-signal fingerprint** (2026-12-23 tightening after run174,
   where BF6232 exploitation and BF6247 exploration shared the identical
   canonical signal XAGUSD H1 `ref_h10`/entry 12/`move_k 0.4` under
   different family names and passed on the rule-name difference alone) —
   built from actual signal components only. Narrative name fields (slot,
   family, mechanism, counterparty, ...) never enter it; `rule`/`*_mech`
   are also stripped when the spec carries explicit computation components
   (`*_kind`/`*_params`), because the engine then dispatches on
   kind+params and the names are family labels. In legacy specs with no
   explicit components the rule name **is** the computation identifier and
   stays in the tuple — stripping it there would merge thousands of
   genuinely different computations sharing only an execution shape. New
   cards must carry explicit computation components in `canonical`.

Near matches (same symbol + rule + direction) warn
(`near_proximity_warning`) and require a written distinct mechanism; they
do not pass silently and are not hard rejects.

Full history, the eight original duplicate groups, the run174 hole, and
the fix are documented in `signal-spec-duplication-audit-2026-12-22.md`.

## Index snapshot

`signal-fingerprint-index-2026-12-22.json` is the summary index rebuilt
2026-12-23 after the tightening: **6,268 prior cards, 30,575 full-spec
fingerprints, 30,570 canonical-signal fingerprints, 8 duplicate
full-spec groups, 9 duplicate canonical-signal groups** (the ninth is
BF6232/BF6247). It is a summary (counts + duplicate groups), not the
fingerprint corpus itself, which is why it is only 7,388 bytes.

Regenerate it from the operational sealed-card corpus with:

```bash
python3 signal_fingerprint_gate.py index \
  --prior-dir <operational production dir with batch-*-sealed-cards-*.json> \
  --out signal-fingerprint-index-2026-12-22.json
```

## Tests

```bash
python3 test_signal_fingerprint_gate.py   # 6/6 passed at deposit
```

Three of the six tests are self-contained. Three
(`test_audit_groups_reproduced`,
`test_duplicate_candidate_rejected_novel_passes`,
`test_run174_pair_same_signal_under_different_names_rejected`) read the
sealed-card corpus from the test file's own directory, so they only pass
where that corpus sits beside the gate — i.e. in the operational workspace
copy, or in an overlay of this snapshot onto that corpus. The corpus
itself (thousands of sealed batch files) is operational research data and
is deliberately **not** deposited here; this snapshot carries the gate,
its tests, the summary index, and the audit.

Usage:

```bash
python3 signal_fingerprint_gate.py check CANDIDATE.json [--prior-dir DIR]
# exit 0 = pass, 2 = duplicate rejected, 1 = usage/IO error
```

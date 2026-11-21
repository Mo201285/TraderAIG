# Time & Tournament-Window Fail-Closed Hardening (P0)

> **Date:** 2026-11-19
> **Goal:** Ensure broker/program time and tournament/challenge windows are evaluated consistently and **fail closed** end-to-end (no entries when time/window/clock is unknown or closed), while keeping enforcement/controls active as required by design.

## 1. Design intent (target behavior)

- **Window questions are separate:** (a) does a policy/program govern the account, (b) are terms known/gradeable, (c) is the window/clock known and open for *new entries*. A closed or unknowable window must **not** disable risk/challenge enforcement; it must refuse new entries/opening positions.
- **Fail closed:** unknown broker clock/offset for a bounded window, unresolved/ambiguous program for a declared tournament context, or unverifiable/unknown governing terms => no permission to open new positions (and restrictive posture where applicable).
- **Correct time base:** compare policy effective windows against the correct broker/local window clock/offset (not naive host time assumptions); daily-loss/day boundaries must align with provider/broker day semantics where defined.

## 2. Current implementation (observed)

- **`challenge/registry.py`:** `PolicyResolution`/`resolve_ex` distinguish `resolved`, `no_candidates`, `window_closed`, `clock_unknown`; `_window_open` treats bounded windows with missing offset/moment knowledge as **not open / not knowable** (`clock_known=False` path) when appropriate; `broker_local_now` applies offset. Resolution can ignore window to retain governing terms for enforcement contexts.
- **`challenge/live.py`:** `TournamentStatus` separates `applies`, `managed` (terms known), `window_open`, `clock_known`, and `can_open_new_position` (false when terms unknown, clock unknown, or window shut) with explicit refusal reasons; deliberately named programs keep governing terms across closed windows.
- **`challenge/service.py` / headroom/state:** baselines must be gradeable/provenanced; ungradeable/incomplete baselines refuse grading/ALLOW; state and headroom integrate policy/tournament status.

## 3. End-to-end verification checklist & hardening actions

| Path / concern | Required behavior | Action | Priority |
|---|---|---|---|
| Policy resolution with bounded window and no offset | `clock_unknown` => window not open/knowable, refuse entries | **Done:** normal resolution already refuses; `ignore_window=True` (governing-terms path) now also propagates `clock_known=False` instead of claiming a known clock by default. `live.tournament_status` keeps using the normal window resolution for entry permission. Tests in `tests/test_challenge_tournament_window.py` pin both unknowable and answerable ignored windows. | P0 |
| Window closed (end reached / not started) | Refuse new entries; keep enforcement of known terms active | **Verify** governor/desk/entry gates consult `can_open_new_position`/tournament status (not "unmanaged") | P0 |
| Host vs broker time | No silent fallback to host-local assumptions for bounded broker windows | Audit all time comparisons; ensure offsets are explicit/sourced per policy/account context | P0 |
| Daily/day-boundary (daily loss) | Rollover at broker/provider day boundary; persisted epoch survives restart | **Verified:** the real-process durability suite now boots `python -m main` (production rehydrate path), seeds an owned principal over HTTP, and proves declared baselines and `day_epoch` survive a hard kill. Bare `uvicorn operations.api:app` skips identity rehydration and is no longer used as a false restart proof. Day rollover uses the configured broker offset or an injected `day_epoch`, never a host-local assumption. **§12.31:** when neither a registered offset nor a live broker measurement exists, the write path passes `None` and the baseline keeps a prior known epoch / leaves an unset one unset — no UTC-default `day_epoch` is persisted. `day_boundary_known`/`day_boundary_source` surface the basis. | P0/P1 |
| Challenge status/headroom APIs & UI | Expose `window_open`, `clock_known`, refusal reasons, offsets/sources | Ensure API responses include and UI surfaces these fields (no ambiguous "ok") | P1 |
| Multiple accounts/programs | Per-account/program resolution (no deployment-wide leakage) | Confirm resolution keys by account binding/provider/program/server/size as applicable | P1 |
| Unknown/missing policy rules | Restrictive/fail-closed for affected permissions | Keep `drawdown_type`/instrument scope unknown handling fail-closed until sourced | P0 |

## 4. Tests & evidence (required)
- Unit/integration tests for: `clock_unknown`, `window_closed`, open window, boundary inclusivity/exclusivity, offset handling, and "closed window keeps enforcement but blocks entries".
- Restart/durability tests for day epoch and baseline low/high-water marks.
- Live verification: `/challenge/status`, `/challenge/headroom`, and decision/entry gating agree on permission/refusal for the same account state.

## 5. Acceptance criteria
- No code path permits opening a new position when window/clock/terms are unknowable or window is closed for a governed tournament account.
- Enforcement/caps remain active per known governing terms even when entries are blocked by window state.
- Time source/offset is explicit, consistent, and surfaced; failures are observable and fail closed.

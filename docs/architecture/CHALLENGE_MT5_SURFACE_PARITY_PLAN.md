# Challenge & MT5 Surface Parity Plan (P0/P1)

> **Date:** 2026-11-19
> **Goal:** Ensure backend challenge/MT5/account-control truth is fully and faithfully represented and controllable (where permitted) in TAIG Dash, with no false success, no client-side authority, and strict auth/ownership parity.

## 1. Current baseline

- **Backend:** rich surfaces for challenge policies/programs/bindings/baselines/states/headroom/status/window, account runtime/decision-desk control, MT5/account connection operations, entitlements/launch-readiness. Time/window resolution includes clock-known and window-open semantics (fail-closed directions in core challenge logic).
- **Dashboard:** `ChallengeManager.tsx` and `lib/api.ts` provide challenge policy/operator-defaults/program binding/account challenge/baseline flows and Decision Desk start/stop/status via authenticated API helpers. This supersedes older reports that showed no challenge UI calls.
- **Known operator constraints:** November Clash (tournament) has provider-unverified `drawdown_type` and `instruments.default` (must remain `unknown`/fail-closed); operator manual defaults are explicitly `operator`, `provider_verified:false`.

## 2. Required parity (API ↔ UI)

### 2.1 Challenge truth & controls
- **Display (authoritative, read-only interpretation):** provider/program/policy version & verification/source, resolved binding, account type, baseline origin/gradeability, state, window/clock status (`window_open`, `clock_known`, open/close), headroom/permission (`allow/restrict/protect/halt`), refusal reasons, missing/unknown rules, and effective entitlements.
- **Controls (governed):** policy registration (sourced), program binding/unbind (scoped), baseline declare/withdraw where allowed, operator defaults per account type (clearly labeled non-provider-verified), state/recovery actions only via authorized, audited endpoints.
- **UX truthfulness:** render `unknown`/`not_applicable` distinctly; never infer provider rules (e.g. drawdown type/instruments) from general rules or heuristics.

### 2.2 MT5/runtime/decision-desk
- **Display:** per-account runtime/worker liveness (`pid/port/instance`, process alive, connected, attach mode, cycles/errors), decision-desk status (symbols/timeframe/cycles/bindings/readiness), MT5 account/terminal state, reconciliation freshness, and open positions/orders counts from authoritative sources.
- **Controls:** runtime start/stop, decision-desk start/stop, MT5 connect/sync/watcher/engine actions as exposed — all owner-scoped, entitlement/guarded, with explicit success/failure and no optimistic/fake success when offline or refused.
- **Safety:** no UI path may imply or grant execution authority; execution remains `APPROVED`-only through all gates.

### 2.3 Error & refusal semantics
- Propagate structured backend reasons (401/403/404/409/422/clock_unknown/window_closed/policy_unknown/ungradeable baseline/entitlement missing) into UI states.
- Distinguish: not configured vs not permitted vs not ready vs blocked by policy/window/clock vs transient/runtime failure.

## 3. Gaps & actions

| Area | Gap/risk | Action | Priority |
|---|---|---|---|
| Window/clock visibility | Users may miss `clock_unknown`/window-closed causes | Surface tournament status, offsets/source, and can-open-new-position/refusal reason prominently | P0/P1 |
| Unknown rules | Drawdown/instruments ambiguity can be misread | Prominent "unknown (fail-closed) / non-provider-verified" badges and block assumptions | P0 |
| Mutations reliability | False-success/offline behavior regresses easily | Ensure all challenge/MT5 mutations report send/result truth; unify error handling | P0 |
| MT5 controls coverage | Partial/uneven exposure across account pages | Inventory and align MT5 connect/sync/engine/runtime controls per account with backend capabilities and guards | P1 |
| Multi-account clarity | Account identity/binding/runtime mapping can be ambiguous | Show `(login, server, venue, account_id)` and active binding/runtime consistently | P1 |
| Entitlement clarity | Commercial record vs effective access can confuse (e.g. override cases) | Display effective entitlements and source (grant/override) separately from product record state | P1 |

**§12.32 helper audit (status update, not a closure of the P1 wiring row):** all typed helpers in `lib/api.ts` map to registered backend routes; only `startAccountRuntime` and `getEntitlementsStatus` are currently consumed by a component, and both are live-gated and re-read authoritative state after mutation. The remaining helpers are intentionally unwired, so there is no client-side authority in them to harden; aligning those controls per account stays a product/UI decision. The one concrete honesty gap found — `ChartPage` reading offline `connected:false`/`engine_running:false` placeholders as known status — is fixed: status flags come only from a live envelope, an offline first load reads unknown, and a failed refresh keeps the last live reading while the feed is marked stale.

**§§12.33–12.34 operator-source invariant:** the `[operator:unverified]` marker the dashboard uses to demote its own prefilled choices is now a shared contract. `POST /challenge/policies` refuses it anywhere a source is claimed (including nested rule sources), and `POST /accounts/{account_id}/challenge-binding` refuses it as enrollment evidence before writing or auditing a binding. Neither check invents a provider-document shape — they only refuse a source that already declares itself unverified, so bypassing the UI cannot turn a manual choice into sourced provider truth or into the per-account claim that decides which policy governs.

## 4. Acceptance criteria
- UI reflects authoritative backend state for challenge window/clock, policy resolution, baseline gradeability, headroom/permission, runtime/desk/MT5 status.
- All challenge/MT5 mutations are authenticated, ownership-scoped, and report real outcomes (including refusals/offline).
- Unknown/non-provider-verified/operator inputs are clearly labeled and never presented as sourced provider truth.
- No client-side path enables or implies trade execution outside governed approvals.

# TraderAIG Repository Blueprint

## System Overview

TraderAIG is a Windows-hosted investment operating core with a Python/FastAPI
service, a React/TypeScript operator dashboard, a bilingual Python operator
console, and a MetaTrader 5 Expert Advisor. The root entry point in `main.py`
starts `operations.api:app`; it can also opt into demo, paper, MT5, CEX, or
backtest paths. See [the project map](./PROJECT_MAP.md) and
[engineering rules](./ENGINEERING%20MAST.md) for the broader operating model
and normative constraints.

The backend composes decision, research, governance, risk, execution, and
learning packages around shared contracts and optional durable persistence.
The dashboard and console are clients of the API, not alternate authorities
for durable operational decisions. The MT5 EA is a separate terminal-side
execution and data-publication boundary.

## Local Interface & Invariants

- `main.main` initializes optional persistence and governance rehydration,
  configures requested runtime engines, and launches Uvicorn with
  `operations.api:app`.
- `main.make_demo_candles`, `main.run_demo`, and `main.run_backtest` provide
  synthetic-data, in-process pipeline, and replay entry points.
- Repository invariants documented in [AGENTS.md](./AGENTS.md) include API
  authority for durable decision state, governed promotion/quarantine, and
  separation of research proposals from live execution.

## Subdirectories & System Boundaries

- [Accounts](./accounts/EGM.md): account registry, isolation, binding, and
  rewards.
- [AI](./ai/EGM.md): gated research/evaluation and DSPy program tooling.
- [Challenge](./challenge/EGM.md): challenge rules, state, and session policy.
- [Company](./company/EGM.md): company-level attribution.
- [Core](./core/EGM.md): shared contracts, state, configuration, and events.
- [Decision](./decision/EGM.md): candidates, opportunities, and theses.
- [Execution](./execution/EGM.md): execution adapters and venue bridges.
- [Governance](./governance/EGM.md): identity, entitlements, and approvals.
- [Intelligence](./intelligence/EGM.md): market context and evidence analysis.
- [Learning](./learning/EGM.md): experience ledger and attribution.
- [Localization](./localization/EGM.md): locale and region support.
- [MT5](./mt5/EGM.md): terminal-side EA source and bridge contracts.
- [Offers](./offers/EGM.md): commercial offer eligibility and redemption.
- [Operations](./operations/EGM.md): API, runtime, intake, health, and recovery.
- [Persistence](./persistence/EGM.md): database sessions, models, and repositories.
- [Portfolio](./portfolio/EGM.md): allocation analysis and proposals.
- [Providers](./providers/EGM.md): external provider and webhook adapters.
- [Research](./research/EGM.md): evidence, knowledge, and research workflows.
- [Risk](./risk/EGM.md): risk decisions and live-stage resolution.
- [Schools](./schools/EGM.md): analytical schools and deliberation.
- [Scripts](./scripts/EGM.md): deployment, operator, and probe entry points.
- [TAIG Dash](./TAIG%20Dash/EGM.md): React/Vite dashboard application.
- [Tests](./tests/): Python test suite; intentionally excluded from package
  contract generation.
- [Tools](./tools/EGM.md): bilingual standard-library operator console.

## Global Invariants

- Durable operational decisions flow through the backend API and governance
  boundary; UI and operator tools do not become independent authorities.
- AI and research components may analyze or propose, but do not bypass governed
  approval to promote or execute live strategies.
- Risk controls and explicit live-mode gates remain authoritative at execution
  boundaries.
- Optional infrastructure must remain optional where the runtime configuration
  defines an in-memory or local fallback.
- Read [AGENTS.md](./AGENTS.md) and the applicable sections of
  [ENGINEERING MAST.md](./ENGINEERING%20MAST.md) before making changes; surface
  conflicts in project sources rather than silently choosing between them.

## EGM and OmniRoute in VS Code

The project exposes EGM through `.github/agents/` and `.agents/skills/`.
Workspace agent profiles adapt the canonical reviewer personas in `egm/agents/`;
skill launchers load and follow the canonical workflows in `egm/skills/`.
Treat the vendored bundle as the source of truth; do not fork its skill text.

Select the installed OmniRoute model in VS Code's model picker before invoking
an EGM skill. The OpenCode alias in `opencode.json` is not proof of the model
identifier registered by VS Code, so the workspace profiles intentionally do
not pin a model ID. This is a project-specific experimental VS Code adapter,
not evidence of official upstream EGM support or reviewer isolation. Record
missing reviewer starts, required reads, and completions, and mark the run
incomplete when any are missing.

The user reports that the OmniRoute extension was installed from the VS Code
Marketplace and connected to the local gateway. This does not by itself prove
that a given EGM session selected that model or that its request traversed the
gateway.

### Use from VS Code

1. Select the `egm` agent from the workspace agent picker.
2. Select the installed OmniRoute model from VS Code's model picker. Do not
   assume the OpenCode alias is the VS Code model ID.
3. Invoke a workspace skill such as `/egm-brainstorm`, `/egm-draft`,
   `/egm-review`, `/egm-review-loop`, `/egm-resolve`, `/egm-drift-report`, or
   `/egm-bootstrap`.
4. Follow the canonical skill's prompts and approval gates. A review is
   incomplete if any required reviewer fails to start or complete.

The configured OmniRoute gateway is local, but its selected upstream may
process prompts remotely. Confirm the model/upstream and get approval before
sending sensitive material. OmniRoute is a development model provider, never a
trading runtime or execution authority.

## Global Side Effects

- `operations.api:app` exposes HTTP routes and coordinates configured services.
- `persistence` can initialize and write the configured database; external
  provider, MT5, and CEX integrations may perform network or terminal I/O when
  explicitly configured and enabled.
- The dashboard performs API and Firebase Authentication requests; the
  operator console sends HTTP requests to the configured API.
- `main.py` may start configured runtime engines and Uvicorn. Do not treat
  importing a package contract as proof that an external service is available.

## System Verification

- Full repository gate, including optional live smoke:
  `powershell -ExecutionPolicy Bypass -File scripts\verify_all.ps1`
- Full repository gate without live smoke:
  `powershell -ExecutionPolicy Bypass -File scripts\verify_all.ps1 -SkipSmoke`
- Backend lint: `python -m ruff check .`
- Backend tests: `python -m pytest -q`
- Dashboard typecheck/build from `TAIG Dash`:
  `node .\node_modules\typescript\bin\tsc --noEmit` and
  `node .\node_modules\vite\bin\vite.js build`
- Live wiring smoke: `powershell -ExecutionPolicy Bypass -File scripts\smoke_live.ps1`

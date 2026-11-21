# Copilot instructions — TraderAIG

`AGENTS.md` is the 60-second brief and `ENGINEERING MAST.md` is the discipline; both
outrank this file. This file only tells Copilot which skills exist and which gates
close a task.

## Agent Skills in this repository

Project skills live in `.github/skills/` (VS Code Copilot location) and are also
loaded by opencode through `skills` in `opencode.json`. Invoke one with `/` in chat
or let relevance load it.

| Skill | Use it when |
|---|---|
| `taig-dashboard-design` | Any change to `TAIG Dash` UI, or a design review. Encodes the Eight-Pillar standard **and** the repo's hard constraints (15 statuses, five tones, four states, no fabricated data, EN/AR RTL). |
| `frontend-design` | Choosing a visual direction for a new surface, before writing markup. |
| `ui-ux-pro-max` | Looking up a specific UI/UX rule or stack pattern (density, chips, charts, focus, RTL). It ships a searchable local catalogue; run `python .github/skills/ui-ux-pro-max/scripts/search.py "<query>" --domain <domain>` from the repo root. |

Composition rule: `ui-ux-pro-max` supplies rules, `frontend-design` supplies
direction, `taig-dashboard-design` has veto. A direction that breaks a hard
constraint is rejected however good it looks.

## Non-negotiable in any UI change

- 15 status labels exactly, in the order defined in `TAIG Dash/src/design/tokens.ts`.
- Five tones only (`ok`, `info`, `warn`, `danger`, `muted`); no raw hex in components.
- LOADING / EMPTY / ERROR / DATA on every data surface (`src/design/states.tsx`).
- No fabricated rows, counts, metrics or timestamps: everything reads through
  `lib/api.ts` + `useData`. Mocks stay in `lib/mocks.ts` behind the banner.
- EN + AR with real RTL, Cairo for Arabic, logical CSS properties.
- No route renames or inventions; every `lib/api.ts` literal is a registered route.

## Closing a task

- Dashboard: `node .\node_modules\typescript\bin\tsc --noEmit` and
  `node .\node_modules\vite\bin\vite.js build` inside `TAIG Dash`.
- Guards: `python -m pytest -q tests/test_operations/test_design_system.py tests/test_operations/test_dashboard_honesty.py`.
- Backend/lint: `python -m pytest -q`, `python -m ruff check .` from the repo root.
- AI/LLM components propose and interpret; they never place trades, promote,
  quarantine, or change production risk. Every such payload carries
  `is_authorisation: False` and routes to `risk/governor.py` or Governance OS.

---
name: taig-dashboard-design
description: Design and review TAIG Dash interfaces against the project's Eight-Pillar $10K design standard. Use when creating, restyling, or reviewing any page, component, or layout in TAIG Dash, or when checking a UI change against the 15-status vocabulary, the five-tone colour system, bilingual EN/AR RTL, motion limits, and the no-fabricated-data rules.
---

# TAIG Dashboard Design

A design discipline for `TAIG Dash` (React 19 + Vite + Tailwind v4), built from the
Eight-Pillar `$10K Checklist` (Metics Media, field guide No. 01) and then bounded by
what this repository already ratifies. The pillars say what makes an interface feel
expensive; the constraints below say what this interface is not allowed to break to
get there.

Two facts decide whether you should read further:

- **Taste is not the deliverable here.** An operator watches this surface for hours
  under risk. Hierarchy, legibility and honesty beat novelty.
- **Every number on screen must be traceable to a route.** A beautiful fabricated
  row is a defect, and the repository has tests that say so.

## When to use

- Adding, restructuring, or restyling a page, panel, table, form, or empty state.
- Choosing type scale, spacing, tone, density, or motion for a surface.
- Reviewing a UI diff before it is declared done.
- Fixing an RTL/Arabic regression.

## When not to use

- Backend logic, risk, execution, payments, governance, evidence recording.
- Non-visual performance work, infra, scripts, docs.
- Any request to "make it look premium" that would require inventing data,
  a status, a tone, a route, or a font. Refuse the invention, not the polish.

## Hard constraints (not trade-offs)

Breaking any of these makes the change wrong, not "a stylistic choice":

1. **Status vocabulary is fixed**: exactly the 15 labels in `src/design/tokens.ts`,
   in order: LIVE, PAPER, RESEARCH, WATCH, BLOCKED, VETOED, PENDING, VALIDATED,
   QUARANTINED, FAILED, HEALTHY, DEGRADED, EMPTY, LOADING, ERROR. No sixteenth.
2. **Five tones only**: `ok`, `info`, `warn`, `danger`, `muted` from `toneColors`.
   No raw hex in a component. A tone carries governance meaning
   (BLOCKED/VETOED = danger); recolouring it is a semantic change.
3. **Four states on every data surface**: LOADING, EMPTY, ERROR, DATA, from
   `src/design/states.tsx`. Missing EMPTY is an implied claim of data.
4. **No fabricated content**: rows, counts, metrics, KPIs, version strings,
   timestamps. Everything reads from `lib/api.ts` through `useData`. Mocks live in
   `lib/mocks.ts`, stay behind the live/mock banner, and never render as live.
5. **Bilingual EN/AR with real RTL**: every new string gets both languages; Arabic
   uses Cairo, logical CSS properties (`margin-inline-start`, not `margin-left`),
   and LTR numerals/IDs inside RTL text.
6. **Routes are frozen**: do not rename, remove, or invent one. Every literal in
   `lib/api.ts` must be a route FastAPI actually registers.
7. **Four typefaces only**: Outfit (display), Inter (body), JetBrains Mono (mono),
   Cairo (Arabic). Do not add a fifth import to `src/index.css`.
8. **Motion whispers**: state transitions only, ≤200ms, and honour
   `prefers-reduced-motion`. No scroll-jacking, parallax, or mount animations.

## TraderAIG product direction

Use **institutional editorial on an Obsidian canvas** for operator surfaces:
quiet structure, clear reading order, and payload-backed decisions before
supporting detail. Treat the visual trends below as tools with bounded roles,
not as a template to apply everywhere:

- **Bento grids**: use asymmetric spans only when they establish real
  information priority (for example, the command overview). Keep dense tables
  and monitoring lists in readable rows; do not turn every section into tiles.
- **Refined glass**: reserve translucency and blur for a small number of
  navigational or summary surfaces. Data-heavy cards and tables need stable,
  opaque-enough surfaces and readable contrast.
- **Spatial 3D**: keep one explanatory focal object on the public landing page
  only. It must not be required to understand an operator decision, and it must
  not delay or obscure live data.
- **Obsidian / dark luxury**: use the existing background and semantic color
  tokens. Restraint, spacing, and hierarchy provide polish; do not add neon
  gradients, raw component hex values, or new tones.
- **Editorial minimalism**: prefer sentence-case labels, short explanations,
  visible source and state, and whitespace over decorative eyebrows, borders,
  or repeated card chrome.
- **Intent-driven UI**: contextual navigation and read-only filtering may help
  users find relevant, real payloads. AI may explain or suggest; it must never
  fabricate data or gain authority to approve, promote, quarantine, change
  risk, or execute.
- **Fluid layout and micro-interactions**: use responsive grids, logical
  properties, and existing typefaces; motion responds to a user action or
  state change, stays within the 200ms limit above, and respects reduced
  motion. Do not add parallax or continuous ambient motion to operator views.

For design work, `frontend-design` chooses a page-specific point of view,
`ui-ux-pro-max` supplies narrowly verified pattern guidance, and this skill
checks the result against TraderAIG's data, governance, accessibility, and
bilingual constraints. A catalog recommendation never overrides those
constraints.

## The Eight Pillars, translated to this surface

| # | Pillar (original) | What it means in TAIG Dash | How it is verified |
|---|---|---|---|
| 1 | Point of view, not a template | One written design intent per page; the page commits to a reading order and keeps it. Constraints over taste. | Intent paragraph exists in the change description |
| 2 | Typography that does work | Scale and weight carry hierarchy across the four ratified faces. The original checklist says "not Inter"; **here Inter is ratified as body** — the rule becomes "no fifth face". | No new `@import` or font-family; hierarchy readable at 100% zoom |
| 3 | A restrained colour system | Five tones, used consistently. Premium reads as restraint, not gradients. | No hex outside `tokens.ts`; grep the diff for `#` and `rgb(` |
| 4 | Hierarchy that breathes | Three-second rule: the eye lands on **verdict → money → action**, then detail. Whitespace and scale, not borders. | Ask "what is the decision here?" and find it in 3s |
| 5 | Imagery with intent | No hero art, no stock photos. Charts, tables, sparklines are the imagery; icons are SVG, never emoji. | No image assets added; no emoji in labels |
| 6 | Motion that whispers | State change only, ≤200ms, reduced-motion honoured. A monitor surface must not move on its own. | Transition durations in the diff; reduced-motion branch present |
| 7 | Mobile that's designed, not shrunk | 44×44 minimum targets, no horizontal scroll, tables collapse to key columns + a detail view, safe areas respected. | Narrow viewport pass; tap targets measured |
| 8 | The invisible expensive stuff | `tsc` + `vite build`, WCAG AA contrast (4.5:1 body), keyboard nav with visible focus, semantic HTML, reserved space so nothing shifts. | The gates below, plus a keyboard-only pass |

## How the three skills compose

- `ui-ux-pro-max` — look up a rule before deciding (density, chips, charts, RTL,
  React/Tailwind implementation). Search it; do not guess.
- `frontend-design` — when the surface genuinely needs a point of view, use it to
  choose direction. It is a designer's brief, not a licence to invent data.
- `taig-dashboard-design` (this skill) — the veto. Any direction that fails a hard
  constraint above is rejected regardless of how good it looks.

```bash
# rule lookup (run from the repository root)
python .github/skills/ui-ux-pro-max/scripts/search.py "dense data table row height" --stack react
python .github/skills/ui-ux-pro-max/scripts/search.py "arabic numerals bidi" --domain ux --rtl
python .github/skills/ui-ux-pro-max/scripts/search.py "status chip label wraps" --domain ux
```

## Workflow

1. **Write the intent.** One paragraph: who reads this page, what decision it
   supports, what the eye must hit first. No intent, no diff.
2. **List the files you will touch and why.** If the list needs a new status, tone,
   route, or font, stop — that is a governance change, not a design change. Raise it.
3. **Read the existing pattern.** Reuse `src/design/` components and the page's
   loader shape. Forking a shared component to restyle one page is how a design
   system dies.
4. **Build data-first**: loader → four states → layout → typography → tone. Never
   layout first with placeholder content; placeholder content survives review.
5. **Self-check** against the pillars, marking pass/fail for each of the eight.
6. **Run the gates.**

## Gates (a page is not done until these pass)

```powershell
cd "C:\projac\TraderAIG\TAIG Dash"
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build

cd "C:\projac\TraderAIG"
python -m pytest -q tests/test_operations/test_design_system.py tests/test_operations/test_dashboard_honesty.py
python -m ruff check .
```

`tsc` and `vite build` are the floor. The two pytest files are the actual design
review: they guard the 15 statuses and their EN/AR renderings, the re-export rule,
the absence of fabricated rows, and that every route literal is registered.

## Review questions (ask them in this order)

1. What is the single decision this screen supports? Is it the first thing seen?
2. Does every visible number trace to a route in `lib/api.ts`?
3. Are LOADING, EMPTY, ERROR actually reachable, or only DATA?
4. Does a 16th status, a sixth colour, or a fifth font appear anywhere in the diff?
5. In Arabic: does `dir` flip cleanly, do numerals stay LTR, do icons mirror?
6. At 375px: anything scrolling horizontally? Any target under 44px?
7. Tab order: can every action be reached and seen without a mouse?
8. Does anything animate that the operator did not cause?
9. What happens with a 200-row table and a 20-character label?
10. Would an operator who has used this for a year be surprised by this screen?

## Anti-patterns (generated-UI tells, check yourself against them)

Card grid applied to everything · gradient hero · emoji as icons · invented KPI
tiles · "Lorem" or sample rows left in · purple-blue gradient · `rounded-3xl`
everywhere · centred text inside tables · hover-only affordances · animation on
every mount · grey-on-grey body text · focus ring removed · tooltip as the only
label · Arabic bolted on afterwards · a new status because the payload "needed"
one.

## Reference

- [The $10K Checklist, as delivered](./references/10k-checklist.md) — the source
  text the eight pillars are drawn from.
- Repository rules that outrank this skill: `AGENTS.md`,
  `tests/test_operations/test_design_system.py`,
  `tests/test_operations/test_dashboard_honesty.py`.

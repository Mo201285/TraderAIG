# Components / UI

## Overview

Shared presentation primitives used by every page and shell in `src/components`. The
module is deliberately thin: it centralises typography selection for the `en`/`ar`
locales, card and header chrome, state chips and buttons, and a handful of small
data-visualisation helpers. It owns no application state, performs no data fetching and
is safe to render from any component tree.

## Interface

- `shared.tsx:ff` — body font family for a `Language` (`--font-arabic` vs `--font-body`).
- `shared.tsx:fd` — display font family for a `Language`.
- `shared.tsx:isRtl` — boolean direction helper, true only for `"ar"`.
- `shared.tsx:Card` — padded bordered surface accepting `style`, `className`, `onClick`, `onMouseDown`.
- `shared.tsx:SectionLabel` — uppercase monospace section caption.
- `shared.tsx:PageHeader` — title/subtitle block with an optional `actions` slot.
- `shared.tsx:StateChip` — tinted status pill driven by a single colour string.
- `shared.tsx:Btn` — button with `primary | ghost | danger | accent` variants.
- `shared.tsx:ScoreBar` — 0..100 mini bar with green/amber/red thresholds at 80/60.
- `shared.tsx:Divider` — one-pixel horizontal rule.
- `shared.tsx:Tab` — controlled tab strip over `{ id, label }` descriptors.
- `shared.tsx:MetricTile` — labelled metric with `default | good | bad | warn | accent` tone.
- `shared.tsx:Sparkline` — inline SVG polyline/area from a numeric series.
- `shared.tsx:ProgressRing` — circular percentage gauge with centred numeric label.
- `shared.tsx:StatusDot` — coloured dot with optional label.
- `shared.tsx:SourceBadge` — provenance badge for `checking | live | mock | offline`.
- `shared.tsx:ProvenanceState` — exported union type consumed by `SourceBadge`.
- `shared.tsx:Timeline` — vertical event timeline over `{ time, title, detail?, color, icon? }`.
- `shared.tsx:Grid` — fixed-column CSS grid wrapper.
- `shared.tsx:TwoCols` — two-pane grid with configurable `leftSpan`/`rightSpan`.

Re-exports from the design system: `shared.tsx:EmptyState`, `shared.tsx:ErrorState`,
`shared.tsx:LoadingState`, `shared.tsx:StatusChip`, `shared.tsx:UnreachableState`
(originals live in `../../design`).

## Invariants

- Every symbol is a pure function component or helper; the module imports nothing but
  `Language` from `../../types` (`shared.tsx:Card`, `shared.tsx:Sparkline`).
- `ff` and `fd` never branch on anything except the `Language` argument
  (`shared.tsx:ff`, `shared.tsx:fd`).
- `Card` applies its defaults first and spreads the caller's `style` last, so callers can
  override border, padding and background (`shared.tsx:Card`).
- `StateChip` builds translucency by appending hex alpha suffixes to `color`, so callers
  must pass a six-digit hex value or a CSS variable that supports it (`shared.tsx:StateChip`).
- `Sparkline` renders an empty sized `div` when fewer than two points are supplied, and
  normalises the series to the supplied `height` (`shared.tsx:Sparkline`).
- `ProgressRing` clamps input to 0..100 before computing the dash offset
  (`shared.tsx:ProgressRing`).
- `SourceBadge` prefers an explicit `state`, otherwise derives it from `loading` and
  `reachable`, and only shows a sync time when offline (`shared.tsx:SourceBadge`).
- `Grid` and `TwoCols` use `minmax(0, 1fr)` tracks so children can shrink instead of
  overflowing (`shared.tsx:Grid`, `shared.tsx:TwoCols`).

## Side Effects

- `Btn` writes `opacity` directly on the DOM node during `onMouseEnter`/`onMouseLeave`
  when enabled (`shared.tsx:Btn`).
- `Card` forwards caller event handlers but installs none of its own
  (`shared.tsx:Card`).
- `Sparkline` and `ProgressRing` render SVG only; they do no measurement or layout
  observation (`shared.tsx:Sparkline`, `shared.tsx:ProgressRing`).
- No module-level state, timers, network calls or storage access exist in this file.

## Verification

From the `TAIG Dash` directory:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
```

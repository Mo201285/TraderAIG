# The $10K Checklist

Transcribed from `The_10K_Checklist.pdf` — METICS MEDIA, Field Guide No. 01,
"Claude Code Era", MMXXVI. Eight things that separate a $10K website from a $200
one. Source of the pillar table in `../SKILL.md`.

> The order and wording below follow the PDF. Where a pillar conflicts with what
> this repository has already ratified (typography, statuses, tones), the repo
> wins — see "Hard constraints" in the skill.

**01 — Point of view, not a template.**
The site commits to a specific design direction — brutalist, editorial,
dark-luxury, retro-modern, whatever — and executes it without flinching. A $200
site is generic. A $10K site has taste.

**02 — Typography that does work.**
A paired display + body face, neither of them Inter or Roboto. Scale and weight
carry hierarchy. The headlines feel chosen, not defaulted.

**03 — A restrained color system.**
Three to five colors, used consistently. No rainbow palettes. Premium signals
through restraint, not decoration.

**04 — Hierarchy that breathes.**
Whitespace, scale, and contrast tell the viewer where to look without effort. The
page has a clear primary, secondary, tertiary — no flat walls of content.

**05 — Imagery with intent.**
Not Unsplash defaults everyone's seen. Either custom photography, generated assets
that match the art direction, or curation tight enough that the images feel
commissioned.

**06 — Motion that whispers.**
Micro-interactions and scroll behavior feel hand-crafted, not AOS-fade-up slop.
The bar: a designer would nod, not roll their eyes.

**07 — Mobile that's designed, not shrunk.**
Layout decisions for phone are different from desktop, not the desktop version
compressed. This is where 90% of cheap sites collapse.

**08 — The invisible expensive stuff.**
Sub-2s load, WCAG AA contrast, keyboard navigation, semantic HTML, real meta
tags. Viewers don't see it directly but they feel "this site is fast and works" —
the felt difference between expensive and cheap.

---

## Where this checklist does not transfer to TAIG Dash

| Pillar | Why it bends here |
|---|---|
| 02 Typography | Inter is the ratified body face in `src/index.css`. The operative rule becomes "no fifth face", not "replace Inter". |
| 03 Color | The palette is not taste: five tones carry governance meaning. Three-to-five is satisfied; adding a colour is a semantic change. |
| 05 Imagery | A control plane has no hero. The data visualisation is the imagery; decorative assets are noise. |
| 06 Motion | Marketing motion is unaffordable on a surface watched for hours. State transitions only. |
| 07 Mobile | Table-heavy surfaces need collapse-to-key-columns, not a scaled desktop grid. |
| 08 Invisible | Identical intent, heavier bar: the four states, the status vocabulary and route registration are also part of "it works". |

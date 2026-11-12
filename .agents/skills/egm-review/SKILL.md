---
name: egm-review
description: "Use EGM Goldfish reviewers to critique a design document in stages and produce an evidence-based review report."
argument-hint: "Provide the design document path and review scope."
---

# EGM Review (Workspace Adapter)

Canonical workflow: `../../../egm/skills/egm-review/SKILL.md`.

Read and follow the complete canonical skill and every required standard.
Dispatch the registered `.github/agents/egm-*.agent.md` reviewers in fresh
subagent calls, following the canonical stage order and human approval gates.
Record every missing reviewer start, required read, or completion as not run;
never replace a missing reviewer with an inline review.

Choose the OmniRoute model in the VS Code model picker before starting if this
work should use OmniRoute. The selected model and its upstream determine where
prompts and documents are processed; ask before sending sensitive project
content. This skill does not configure a model or call the OmniRoute API
directly.

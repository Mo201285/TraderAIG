---
name: egm-review-loop
description: "Use EGM's adversarial review loop for design documents, implementation plans, and repository contracts."
argument-hint: "Provide the target file, semantic scope, reviewers, standards, and reading list."
---

# EGM Review Loop (Workspace Adapter)

Canonical workflow: `../../../egm/skills/egm-review-loop/SKILL.md`.

Read and follow the complete canonical skill and its required references.
Dispatch only the registered EGM reviewer agents. Preserve confirmation,
iteration, resolution, and human approval gates. Do not claim isolation beyond
what the VS Code host can demonstrate; missing reviewers make the round
incomplete.

Choose the OmniRoute model in the VS Code model picker before starting if this
work should use OmniRoute. The selected model and its upstream determine where
prompts and documents are processed; ask before sending sensitive project
content. This skill does not configure a model or call the OmniRoute API
directly.

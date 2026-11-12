---
name: egm-drift-report
description: "Use EGM to compare design documents and repository contracts with current code and report only verified drift."
argument-hint: "Provide the design or documentation directory to inspect."
---

# EGM Drift Report (Workspace Adapter)

Canonical workflow: `../../../egm/skills/egm-drift-report/SKILL.md`.

Read and follow the complete canonical skill. Verify each claim against the
current source and write only evidence-backed discrepancies to the prescribed
report artifact. Do not treat plans as claims of existing implementation.

Choose the OmniRoute model in the VS Code model picker before starting if this
work should use OmniRoute. The selected model and its upstream determine where
prompts and documents are processed; ask before sending sensitive project
content. This skill does not configure a model or call the OmniRoute API
directly.

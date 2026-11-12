---
name: egm-resolve
description: "Use EGM to classify review findings, propose precise document fixes, and pause for the required human decision."
argument-hint: "Provide the review target and the completed findings list."
---

# EGM Resolve (Workspace Adapter)

Canonical workflow: `../../../egm/skills/egm-resolve/SKILL.md`.

Read and follow the complete canonical skill. Resolve only supplied review
findings, preserve evidence and categories, write the required artifact, and
stop at each human decision gate. Do not apply a proposed fix before approval.

Choose the OmniRoute model in the VS Code model picker before starting if this
work should use OmniRoute. The selected model and its upstream determine where
prompts and documents are processed; ask before sending sensitive project
content. This skill does not configure a model or call the OmniRoute API
directly.

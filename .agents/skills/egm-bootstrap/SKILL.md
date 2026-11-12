---
name: egm-bootstrap
description: "Use EGM to create or update repository package-contract documentation, with its mandatory directory-count approval gate."
argument-hint: "Provide the subtree and target contract filename."
---

# EGM Bootstrap (Workspace Adapter)

Canonical workflow: `../../../egm/skills/egm-bootstrap/SKILL.md`.

Read and follow the complete canonical skill. Bootstrap is documentation-only.
Map the tree incrementally and request approval before full-tree execution when
the canonical directory threshold is exceeded. Never spawn unbounded workers
without explicit approval. If the VS Code host cannot provide the required
scout or worker delegation, stop and report the workflow incomplete.

Choose the OmniRoute model in the VS Code model picker before starting if this
work should use OmniRoute. The selected model and its upstream determine where
prompts and documents are processed; ask before sending sensitive project
content. This skill does not configure a model or call the OmniRoute API
directly.

# Project skills

Canonical project skills, in the location VS Code Copilot reads
(`.github/skills/`). `opencode.json` also loads this directory, so one copy serves
both agents — do not copy skills into `.agents/skills/` or `.claude/skills/`, a
duplicate name in two locations shows up twice in VS Code's skill list.

| Skill | Origin | Notes |
|---|---|---|
| `taig-dashboard-design` | Written for this repository | Eight-Pillar $10K standard + this repo's hard constraints. Source text in `references/10k-checklist.md`. |
| `frontend-design` | `anthropics/skills` → `skills/frontend-design/` | Unmodified: `SKILL.md` + `LICENSE.txt`. |
| `ui-ux-pro-max` | `nextlevelbuilder/ui-ux-pro-max-skill` → `.claude/skills/ui-ux-pro-max/` | Data-driven; ships `data/`, `references/`, `scripts/`. |

## Local changes to upstream skills

`ui-ux-pro-max/SKILL.md` is patched in exactly one place: the search command used
`${CLAUDE_PLUGIN_ROOT}/.claude/skills/...`, which does not exist in this layout.
It now reads `.github/skills/ui-ux-pro-max/scripts/search.py`, run from the
repository root. `scripts/tests/` was not copied (development fixtures only).
Everything else is verbatim upstream.

To update the skill, re-copy the directory and re-apply that one substitution —
`skills-lock.json` holds the installed hash, so drift is visible.

## Verifying an install

```powershell
# 1. the catalogue answers
python .github/skills/ui-ux-pro-max/scripts/search.py "dense data table row height" --stack react

# 2. the skill shows up in VS Code: / menu in chat, or Chat: Open Customizations -> Skills
# 3. opencode sees it too (from repo root)
opencode --print-skills   # if the CLI supports it; otherwise check the skills list in-session
```

Frontmatter must keep `name` equal to the directory name and the description under
1024 characters, or Copilot silently skips the skill.

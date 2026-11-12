# Vendored EGM runtime

- Upstream: <https://github.com/google/elephant-goldfish-model>
- Version: `0.1.0`
- License: Apache-2.0 (see `LICENSE`)
- Vendored on: 2026-11-06
- Source: `C:\Users\MO85\.claude\plugins\cache\egm\egm\0.1.0`

This directory is a self-contained runtime bundle: `skills/` (7 skills),
`agents/` (9 personas), `resources/` (document standards and execution
instructions), `docs/`, and the harness manifests.

Do not edit upstream skill or persona text here. Re-vendor the bundle when
upgrading. Project-specific conventions belong in `AGENTS.md` and in the
individual `EGM.md` contracts, not in the vendored copy.

The bundle is wired for OpenCode through:

- `opencode.json` → `skills` path (project-local)
- `~/.config/opencode/opencode.jsonc` → `skills` path (global)
- `.opencode/agents/egm*.md` (project) and `~/.config/opencode/agents/egm*.md` (global)
- `.opencode/commands/egm-*.md` (project) and `~/.config/opencode/commands/egm-*.md` (global)

Other harnesses can use the manifests kept in this directory
(`.claude-plugin/`, `.codex-plugin/`, `.cursor-plugin/`, `com.github.copilot/`,
`.agents/plugins/`) or the adapter in `adapters/opencode/`.

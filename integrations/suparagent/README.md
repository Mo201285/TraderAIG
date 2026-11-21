# Suparagent integration for TraderAIG

## Status

Suparagent is checked out at `C:\projac\suparagent`, pinned to commit
`8ededd4b0f6b0021ac507d0ca05ae83bce48a2df`. Its source setup installs the
backend, web UI, and desktop dependencies. The eight importable EGM agent
profiles are in `agents\`; they are derived from TraderAIG's `.github\agents\`
and `egm\agents\` definitions.

The profiles are **chat-only adaptations**, not executable EGM agents. They do
not grant file, shell, workspace, or subagent access. OpenAI-compatible engines
in Suparagent cannot call tools, and cannot perform the independent reviewer
dispatch required for a complete EGM workflow.

## Import and configure

1. Start Suparagent from its source checkout:

   ```powershell
   cd C:\projac\suparagent\desktop
   npm run start
   ```

   Suparagent requires signing in to its app account before protected API
   operations such as listing or importing agents. Complete that sign-in
   yourself; no account or credential was created as part of this setup.
2. In Suparagent, import the eight `agents\*.agent.json` files from this
   directory through **Agents → Import**.
3. Configure **Settings → Engines → OpenAI-compatible**:
   - Base URL: `http://127.0.0.1:20128/v1`
   - Default model: `omni-glm`
   - Enter the OmniRoute API key in the local settings UI; do not put it in
     these files, source control, or a command line.
4. Assign the OpenAI-compatible engine to each imported profile. Keep the
   profiles' default **Ask first** approval mode.
5. To request a review, paste or attach the relevant document/content. A path
   alone is not readable by this chat-only engine. Ask for any codebase claims
   or source searches to be marked unverified unless the evidence is supplied.

Suparagent stores the endpoint credential encrypted at rest. The configured
OmniRoute gateway is local, but its upstream model may process prompts off this
computer. Do not submit `.env` files, API keys, account identifiers, MT5 data,
or live trading records.

## Boundaries and operational effect

- The OpenAI-compatible adapter is conversation-only: it does not read the
  TraderAIG checkout, search files, run commands, edit files, delegate, or place
  trades. The profiles are role prompts, not autonomous project agents.
- Desktop mode enables local execution and tools for engines that support them.
  Do not connect CLI/ACP engines, grant workspace access, or attach a computer
  for these EGM profiles. Keep this workspace separate from TraderAIG.
- OpenCode support in Suparagent is experimental, and its permission override
  is not proven. The recommended connection here is the OpenAI-compatible
  OmniRoute endpoint, not Suparagent's OpenCode engine.
- This does not embed Suparagent in TAIG Dash or connect it to trading,
  governance, risk, account, or execution APIs. Its current value is organizing
  prompt-only tasks such as summarizing supplied documents, drafting review
  checklists, and comparing supplied text. It cannot independently verify
  repository facts or improve live-site performance.
- A future website integration would need a separate, authenticated,
  read-only API exposing only sanitized data. It must not expose execution,
  account, governance, or risk mutation routes.

## Profile inventory

| Import file | Role |
|---|---|
| `agents\egm.agent.json` | EGM workflow guide; cannot dispatch reviewers or produce canonical EGM artifacts |
| `agents\egm-zoom-out.agent.json` | Simplicity, reuse, and architecture placement |
| `agents\egm-comprehension.agent.json` | Naive-reader clarity and self-containment |
| `agents\egm-design.agent.json` | Architecture, scalability, and risk critique |
| `agents\egm-structural.agent.json` | Document structure and template compliance |
| `agents\egm-style.agent.json` | Technical writing precision and calibrated claims |
| `agents\egm-implementation-readiness.agent.json` | Implementation-plan actionability |
| `agents\egm-codebase-details.agent.json` | Code/document fidelity using only supplied evidence |

Use the canonical EGM workflows in TraderAIG's `egm\` bundle when a verified
workflow, independent reviewer contexts, source access, or canonical artifacts
are required.

## Setup verification (2026-11-15)

- Source setup completed with Python 3.14.10, and the static desktop UI build
  succeeded. Frontend tests passed (406/406). Suparagent's agent-memory /
  portable-agent package tests passed 39/39 when excluding the one symlink case
  that requires a Windows privilege not available to the test process.
- Desktop unit tests reported 144 passed, 3 failed, and 4 skipped. The failures
  are Windows/environment-specific: a temporary-path drive-letter expectation,
  symlink creation without the required Windows privilege, and a macOS path
  expectation on Windows. No Suparagent source was changed to mask them.
- The source smoke test started the real backend on loopback but stopped at the
  first protected API read: `/api/v1/threads` returned 401 because desktop API
  access requires an app-account sign-in. No agents were imported and no
  OmniRoute credential was saved.
- `npm run doctor` confirms the source checkout is ready, but reports no CLI
  engines on PATH and requires checking sign-in and API-engine readiness inside
  the app. It does not configure or authenticate an engine.
- `npm audit --omit=dev` reported zero desktop-shell advisories and three
  frontend advisories (one critical Next.js advisory and two high-severity
  advisories). The desktop build exports static files; it does not run a Next.js
  server. Dependencies were not force-upgraded because that would change the
  pinned upstream release. The full install audits also counted development
  dependencies: 11 frontend and 9 desktop advisories. Keep the app local; do
  not expose a Next.js dev or server process to a network.

"""Launcher for the live-state bridge scheduled jobs (Phase 1, bundle §6).

Loads the repo .env (operator-provisioned TRADERAIG_LIVE_STATE_CLOUD_URL
and TRADERAIG_LIVE_STATE_TOKEN) and delegates to scripts.live_state_sync,
which reads those values from the process environment and never loads a
.env file itself. Scheduled tasks run THIS file so the bridge token never
appears in a task definition or command line.

Usage:
    python scripts/live_state_sync_run.py push --account-id <id>
    python scripts/live_state_sync_run.py poll-grants
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(REPO_ROOT / ".env", override=False)

from scripts.live_state_sync import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Publish the sanitized recommendations-register snapshot.

Runs on the CLOUD host (the mirror store lives there; the device
is never exposed for a display surface, and the cloud never
governs -- this is read-only display data). Every 5 minutes a
systemd timer / cron runs:

    /opt/traderaig/.venv/bin/python \
        /opt/traderaig/scripts/publish_register_snapshot.py \
        --out /opt/traderaig/register-snapshot.json \
        --s3-uri s3://<site-bucket>/register-snapshot.json

The snapshot is ``operations.register_snapshot.build_snapshot``
over the same ``build_register_feed`` the authenticated
``GET /mirror/register`` serves, sanitized by allowlist. The
register space then reads the snapshot from the site
CloudFront URL (e.g. https://<site>/register-snapshot.json)
instead of the authenticated endpoint.

S3 upload uses the instance IAM role via the AWS CLI, exactly
like ``scripts/backup_cloud_db.py`` -- no credential files, no
env secrets. Without ``--s3-uri`` (and without the
``TRADERAIG_REGISTER_SNAPSHOT_S3_URI`` env var) the run is a
dry run: the snapshot is written locally and nothing is
uploaded. The local file is written to a .tmp name and atomically
renamed, so a concurrent reader never sees a partial snapshot.
A failed upload exits 1 and never touches the local file; a
stale snapshot is shown stale by the reader, never as fresh.

Exit: 0 = snapshot written (+ uploaded when an S3 URI is set);
1 = failure (see log line).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

S3_REGION = "eu-north-1"
AWS_CLI = shutil.which("aws") or "/usr/local/bin/aws"
ENV_S3_URI = "TRADERAIG_REGISTER_SNAPSHOT_S3_URI"


def log(msg):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print("%s %s" % (stamp, msg), flush=True)


def build_live_snapshot(now=None):
    """The sanitized snapshot from the live mirror store."""
    from operations.register_feed import build_register_feed
    from operations.register_snapshot import (
        build_snapshot, validate_snapshot_contract)
    from persistence.db import make_live_session, persistence_enabled

    if not persistence_enabled():
        feed = {"schema": 1, "generated_at": None, "accounts": {},
                "under_review": [],
                "problems": ["persistence is unavailable"]}
        snapshot = build_snapshot(feed, now=now)
        problems = validate_snapshot_contract(snapshot)
        if problems:
            raise ValueError(
                "snapshot_contract_failed: %s" % ",".join(problems[:10]))
        return snapshot
    session = make_live_session()
    try:
        feed = build_register_feed(session)
    finally:
        session.close()
    snapshot = build_snapshot(feed, now=now)
    problems = validate_snapshot_contract(snapshot)
    if problems:
        raise ValueError(
            "snapshot_contract_failed: %s" % ",".join(problems[:10]))
    return snapshot


def write_snapshot(snapshot, out_path):
    """Atomic local write: .tmp then rename over the target."""
    tmp_path = out_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False,
                  separators=(",", ":"))
        handle.write("\n")
    os.replace(tmp_path, out_path)


def upload_snapshot(out_path, s3_uri):
    """Upload via the instance IAM role (no credential files)."""
    cmd = [AWS_CLI, "s3", "cp", out_path, s3_uri,
           "--region", S3_REGION,
           "--content-type", "application/json",
           "--cache-control", "public, max-age=60"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log("FAIL upload %s: %s" % (s3_uri, exc))
        return False
    if proc.returncode != 0:
        log("FAIL upload %s: %s" % (
            s3_uri, (proc.stderr or proc.stdout or "").strip()[:300]))
        return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Publish the sanitized register snapshot.")
    parser.add_argument(
        "--out", default="/opt/traderaig/register-snapshot.json",
        help="local snapshot path (atomic write)")
    parser.add_argument(
        "--s3-uri", default=os.environ.get(ENV_S3_URI, ""),
        help="s3://bucket/key to upload to; empty = dry run "
             "(local write only)")
    args = parser.parse_args(argv)

    started = time.time()
    try:
        snapshot = build_live_snapshot()
        write_snapshot(snapshot, args.out)
    except Exception as exc:  # a silent failure is worse than none
        log("FAIL snapshot build/write: %s" % exc)
        return 1
    counts = {
        acct: group["counts"]
        for acct, group in snapshot["accounts"].items()
    }
    log("snapshot written %s accounts=%s under_review=%d "
        "problems=%d in %.2fs" % (
            args.out, counts, len(snapshot["under_review"]),
            snapshot["problems_count"], time.time() - started))
    if not args.s3_uri:
        log("dry run: no S3 URI set, nothing uploaded")
        return 0
    if not upload_snapshot(args.out, args.s3_uri):
        return 1
    log("uploaded %s" % args.s3_uri)
    return 0


if __name__ == "__main__":
    sys.exit(main())

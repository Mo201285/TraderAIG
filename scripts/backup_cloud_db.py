#!/usr/bin/env python3
"""TraderAIG cloud DB automated backup (Phase 4, item 1).

Source: /opt/traderaig/.data/traderaig.db (WAL mode; traderaig-api keeps running).
Method: sqlite3 ONLINE BACKUP API from a READ-ONLY source connection.
  Never a raw file copy of the live .db: the -wal file holds committed data
  not yet checkpointed into the .db file, so a raw copy would be incomplete.
  The backup API reads the logical database (including WAL content) through
  the source connection, so the snapshot is consistent while the service runs.
  No service stop/restart is needed for a backup.

Destination: /opt/traderaig/backups/traderaig-YYYYMMDD-HHMMSS.db (UTC).
  Written to a .tmp name first, then atomically renamed, so a concurrent
  off-EC2 pull never sees a partial file.

S3 (second durable copy): every verified backup is also uploaded to
  s3://traderaig-db-backups/daily/<name> (and s3://.../weekly/<name> for
  Sunday copies) with the instance IAM role via IMDS -- no credential
  files, no env vars. The upload runs AFTER the local backup is verified
  and published; a failed upload logs FAIL and exits 1 but never touches
  the local file. Pruning on S3 is the bucket lifecycle (expire after
  35 days); this script deletes nothing from S3. Use --no-s3 to skip the
  upload (offline/test use).

Verification (every run): the copy is opened read-only and must pass
  PRAGMA integrity_check == ok AND the key-table counts must equal the source
  counts taken in the same run. Any failure -> non-zero exit + a FAIL line in
  the log. A silent failed backup is worse than none.

Retention (the plan is silent on exact numbers; this is the documented choice):
  daily backups kept 7 days; on Sundays the daily file is also copied to
  weekly/ and weekly copies are kept 4 weeks. The weekly copy is written
  to a .tmp name and atomically renamed: a disk-full failure during the
  copy must never leave a truncated weekly .db that a pull then rejects.

Log: /opt/traderaig/backups/backup.log (one line per run, plus journal output).

Usage: /opt/traderaig/.venv/bin/python /opt/traderaig/scripts/backup_cloud_db.py
Exit: 0 = backup written + verified (+ uploaded to S3 unless --no-s3);
  1 = failure (see log).
"""

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone

DB_PATH = "/opt/traderaig/.data/traderaig.db"
BACKUP_DIR = "/opt/traderaig/backups"
WEEKLY_DIR = os.path.join(BACKUP_DIR, "weekly")
LOG_PATH = os.path.join(BACKUP_DIR, "backup.log")

S3_BUCKET = "traderaig-db-backups"
S3_REGION = "eu-north-1"
AWS_CLI = shutil.which("aws") or "/usr/local/bin/aws"

KEY_TABLES = ["users", "accounts", "challenge_policies",
              "challenge_program_bindings", "audit"]


def utc_now():
    return datetime.now(timezone.utc)


def log(msg):
    line = "%s %s" % (utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"), msg)
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        # Logging must never mask the backup result; journal still has it.
        print(line + " (log write failed)", flush=True)


def table_counts(conn):
    counts = {}
    for table in KEY_TABLES:
        try:
            counts[table] = conn.execute(
                'SELECT count(*) FROM "%s"' % table).fetchone()[0]
        except sqlite3.Error:
            counts[table] = None
    return counts


def prune(directory, keep_days):
    """Delete traderaig-*.db files older than keep_days (by mtime)."""
    now = time.time()
    removed = 0
    for name in os.listdir(directory):
        if not (name.startswith("traderaig-") and name.endswith(".db")):
            continue
        path = os.path.join(directory, name)
        if now - os.path.getmtime(path) > keep_days * 86400:
            os.remove(path)
            removed += 1
    return removed


def copy_weekly_backup(final_path, weekly_path):
    """Copy the verified daily backup to weekly/ atomically.

    A partial weekly file is worse than none: the off-EC2 pull lists it,
    fails its integrity check, and reports the whole backup chain failed
    even though the daily copy is sound (2026-12-20 disk-full incident).
    """
    tmp_path = weekly_path + ".tmp"
    try:
        shutil.copy2(final_path, tmp_path)
        os.replace(tmp_path, weekly_path)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def upload_to_s3(local_path, s3_key):
    """Upload one verified backup file to S3. Raises on any failure.

    Credentials come from the instance IAM role via IMDS (no files, no env).
    This only reads the local file: a failed upload must never touch it.
    """
    dest = "s3://%s/%s" % (S3_BUCKET, s3_key)
    cmd = [AWS_CLI, "s3", "cp", local_path, dest, "--region", S3_REGION]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=180)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError("s3 upload failed (%s -> %s): %r" % (
            local_path, dest, e))
    if proc.returncode != 0:
        raise RuntimeError("s3 upload failed (%s -> %s): %s" % (
            local_path, dest, (proc.stderr or proc.stdout or "").strip()))


def main():
    ap = argparse.ArgumentParser(description="TraderAIG cloud DB backup")
    ap.add_argument("--dest", default=BACKUP_DIR)
    ap.add_argument("--keep-daily", type=int, default=7)
    ap.add_argument("--keep-weekly", type=int, default=4)
    ap.add_argument("--no-s3", action="store_true",
                    help="skip the S3 upload (offline/test use)")
    args = ap.parse_args()

    dest_dir = args.dest
    weekly_dir = os.path.join(dest_dir, "weekly")
    os.makedirs(dest_dir, exist_ok=True)
    os.makedirs(weekly_dir, exist_ok=True)

    ts = utc_now().strftime("%Y%m%d-%H%M%S")
    final_name = "traderaig-%s.db" % ts
    tmp_path = os.path.join(dest_dir, final_name + ".tmp")
    final_path = os.path.join(dest_dir, final_name)

    try:
        if not os.path.exists(DB_PATH):
            raise RuntimeError("live DB not found: %s" % DB_PATH)

        src = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
        try:
            src_counts = table_counts(src)
            if any(v is None for v in src_counts.values()):
                raise RuntimeError(
                    "source counts unreadable: %s" % src_counts)
            dst = sqlite3.connect(tmp_path)
            try:
                last_err = None
                for attempt in range(5):
                    try:
                        src.backup(dst)
                        last_err = None
                        break
                    except sqlite3.OperationalError as e:
                        last_err = e
                        time.sleep(2)
                if last_err is not None:
                    raise last_err
            finally:
                dst.close()
        finally:
            src.close()

        # Verify the copy before publishing it.
        chk = sqlite3.connect("file:%s?mode=ro" % tmp_path, uri=True)
        try:
            integrity = chk.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError("integrity_check failed: %s" % integrity)
            dst_counts = table_counts(chk)
        finally:
            chk.close()
        if dst_counts != src_counts:
            raise RuntimeError(
                "count mismatch src=%s dst=%s" % (src_counts, dst_counts))

        os.replace(tmp_path, final_path)
        # The read-only verification connection leaves -shm/-wal sidecars
        # under the .tmp name; drop them so the backup dir stays clean.
        for suffix in ("-shm", "-wal"):
            try:
                os.remove(tmp_path + suffix)
            except OSError:
                pass
        size = os.path.getsize(final_path)

        # S3 daily upload first (after local publish + verification; a
        # failure here fails the run loudly but never touches the local
        # backup), so the daily copy is durable even if the Sunday
        # weekly copy then runs out of disk.
        s3_keys = []
        if not args.no_s3:
            upload_to_s3(final_path, "daily/" + final_name)
            s3_keys.append("daily/" + final_name)

        # Prune expired backups before the weekly copy so retention
        # itself frees the space the copy needs.
        removed_daily = prune(dest_dir, args.keep_daily)
        removed_weekly = prune(weekly_dir, args.keep_weekly * 7)

        # Weekly copy (Sundays, UTC), atomically via .tmp + rename.
        weekly = None
        if utc_now().weekday() == 6:  # Monday=0 ... Sunday=6
            weekly = os.path.join(weekly_dir, final_name)
            copy_weekly_backup(final_path, weekly)
            if not args.no_s3:
                upload_to_s3(weekly, "weekly/" + final_name)
                s3_keys.append("weekly/" + final_name)

        log("OK backup=%s size=%d counts=%s weekly=%s s3=%s pruned_daily=%d "
            "pruned_weekly=%d" % (
                final_name, size, src_counts,
                os.path.basename(weekly) if weekly else "-",
                ",".join(s3_keys) if s3_keys else "-",
                removed_daily, removed_weekly))
        return 0
    except Exception as e:  # noqa: BLE001 - fail loudly, never silently
        for p in (tmp_path, tmp_path + "-shm", tmp_path + "-wal"):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        log("FAIL error=%r" % (e,))
        return 1


if __name__ == "__main__":
    sys.exit(main())

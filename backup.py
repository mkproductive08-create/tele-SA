#!/usr/bin/env python3
"""Averis database backup script.

Hot-backup via SQLite's built-in API — safe to run while the server is live.
Rotates old backups automatically and can upload off-site via a stub.

Usage:
    python3 backup.py                      # create backup + prune old ones
    python3 backup.py --prune-only         # only remove old backups
    python3 backup.py --keep 7             # keep 7 backups instead of default 30
    python3 backup.py --upload             # create backup + call upload_stub()

Cron — daily at 02:00 AM (standard Linux):
    0 2 * * *  /opt/averis/.venv/bin/python3 /opt/averis/backup.py \\
                   >> /opt/averis/logs/backup.log 2>&1

Termux (install cronie via pkg, enable with sv up crond):
    0 2 * * *  python3 ~/averis/backup.py >> ~/averis/logs/backup.log 2>&1

Weekly + keep only 7 (save space on small VPS):
    0 3 * * 0  python3 backup.py --keep 7 >> logs/backup.log 2>&1

Monitoring:
    Exit 0 = success
    Exit 1 = database not found
    Exit 2 = backup write failed
    Exit 3 = unexpected error
"""
from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# ─────────────────────────────────────────────────────────
# Configuration (override via environment variables)
# ─────────────────────────────────────────────────────────

BASE_DIR    = Path(__file__).resolve().parent
DB_PATH     = Path(os.environ.get("AVERIS_DB_PATH",    BASE_DIR / "averis.sqlite3"))
BACKUP_DIR  = Path(os.environ.get("AVERIS_BACKUP_DIR", BASE_DIR / "backups"))
KEEP        = int(os.environ.get("AVERIS_BACKUP_KEEP", "30"))

# ─────────────────────────────────────────────────────────
# Logging — writes to stdout so cron can redirect it
# ─────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s backup: %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
    stream=sys.stdout,
)
log = logging.getLogger("averis.backup")


def now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


# ─────────────────────────────────────────────────────────
# Core backup
# ─────────────────────────────────────────────────────────

def hot_backup(src: Path, dest: Path) -> int:
    """
    SQLite online backup — consistent even under concurrent WAL writes.
    Uses 64-page steps with a 100 ms sleep between them to minimise
    locking contention on a busy database.

    Returns the byte size of the written backup file.
    """
    src_conn  = sqlite3.connect(src, timeout=10)
    dest_conn = sqlite3.connect(dest)
    try:
        src_conn.backup(dest_conn, pages=64, sleep=0.1)
    finally:
        dest_conn.close()
        src_conn.close()
    return dest.stat().st_size


def verify_backup(path: Path) -> bool:
    """Quick integrity check on the backup file."""
    try:
        conn = sqlite3.connect(path)
        result = conn.execute("PRAGMA integrity_check").fetchone()
        conn.close()
        return result[0] == "ok"
    except Exception:
        return False


# ─────────────────────────────────────────────────────────
# Rotation
# ─────────────────────────────────────────────────────────

def prune(keep: int) -> int:
    """Delete oldest backups, keeping the `keep` most-recent files."""
    files     = sorted(BACKUP_DIR.glob("averis_*.sqlite3"))
    to_delete = files[:-keep] if keep > 0 else files
    for f in to_delete:
        try:
            f.unlink()
            log.info("Pruned  %s", f.name)
        except OSError as exc:
            log.warning("Could not prune %s: %s", f.name, exc)
    return len(to_delete)


# ─────────────────────────────────────────────────────────
# Remote upload stub
# ─────────────────────────────────────────────────────────

def upload_stub(path: Path) -> None:
    """
    Wire this up to copy the backup off-site.
    The function should raise an exception on failure.

    ── Option A: AWS S3 (pip install boto3) ───────────────────────────────
    import boto3
    s3 = boto3.client("s3")
    s3.upload_file(
        str(path),
        os.environ["AVERIS_S3_BUCKET"],
        f"backups/{path.name}",
    )

    ── Option B: rclone (must be installed on the host) ───────────────────
    import subprocess
    subprocess.run(
        ["rclone", "copy", str(path), "remote:averis-backups/"],
        check=True, timeout=120,
    )

    ── Option C: SFTP (pip install paramiko) ──────────────────────────────
    import paramiko
    key  = paramiko.RSAKey.from_private_key_file(os.environ["AVERIS_SFTP_KEY"])
    host = os.environ["AVERIS_SFTP_HOST"]
    user = os.environ["AVERIS_SFTP_USER"]
    dest = os.environ.get("AVERIS_SFTP_PATH", "/backups")
    with paramiko.SSHClient() as ssh:
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(host, username=user, pkey=key)
        with ssh.open_sftp() as sftp:
            sftp.put(str(path), f"{dest}/{path.name}")
    """
    log.debug("upload_stub called for %s (not yet wired)", path.name)


# ─────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(description="Averis database backup utility")
    parser.add_argument(
        "--prune-only", action="store_true",
        help="Remove old backups without creating a new one",
    )
    parser.add_argument(
        "--keep", type=int, default=KEEP,
        help=f"Number of backups to retain (default: {KEEP})",
    )
    parser.add_argument(
        "--upload", action="store_true",
        help="Call upload_stub() after a successful backup",
    )
    parser.add_argument(
        "--no-verify", action="store_true",
        help="Skip post-backup integrity check",
    )
    args = parser.parse_args()

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    # ── Prune-only mode ────────────────────────────────────────────────────
    if args.prune_only:
        removed = prune(args.keep)
        log.info("Prune-only done: %d file(s) removed.", removed)
        return 0

    # ── Pre-flight ─────────────────────────────────────────────────────────
    if not DB_PATH.exists():
        log.error("Database not found: %s", DB_PATH)
        return 1

    db_size = DB_PATH.stat().st_size
    log.info("Starting backup of %s (%d KB)", DB_PATH.name, db_size // 1024)

    # ── Create backup ──────────────────────────────────────────────────────
    stamp    = now_stamp()
    dest     = BACKUP_DIR / f"averis_{stamp}.sqlite3"

    try:
        bk_size = hot_backup(DB_PATH, dest)
        log.info("Backup written: %s (%d KB)", dest.name, bk_size // 1024)
    except Exception as exc:
        log.error("Backup failed: %s", exc, exc_info=True)
        dest.unlink(missing_ok=True)
        return 2

    # ── Integrity check ────────────────────────────────────────────────────
    if not args.no_verify:
        if verify_backup(dest):
            log.info("Integrity check passed: %s", dest.name)
        else:
            log.error("Integrity check FAILED for %s — keeping file for inspection", dest.name)
            return 2

    # ── Remote upload ──────────────────────────────────────────────────────
    if args.upload:
        try:
            upload_stub(dest)
            log.info("Upload succeeded: %s", dest.name)
        except Exception as exc:
            log.warning("Upload failed (backup remains local): %s", exc)
            # Non-fatal — the local backup succeeded.

    # ── Prune old backups ──────────────────────────────────────────────────
    existing = sorted(BACKUP_DIR.glob("averis_*.sqlite3"))
    log.info("Backups before prune: %d", len(existing))
    removed = prune(args.keep)
    remaining = len(sorted(BACKUP_DIR.glob("averis_*.sqlite3")))
    log.info("Pruned %d old backup(s). Retaining %d.", removed, remaining)

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        log.critical("Unexpected error: %s", exc, exc_info=True)
        sys.exit(3)

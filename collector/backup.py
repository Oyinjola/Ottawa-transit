"""Copies raw data to Backblaze B2 and removes old local files once the copy is proven.

A local file is deleted only if it is older than KEEP_LOCAL_DAYS and Backblaze reports
a file of the same name, size and SHA-1 checksum. Nothing is ever deleted from Backblaze.
"""
import gzip
import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from datetime import date, timedelta

from .config import STATIC_SCHEDULE
from .heartbeat import ping
from .redact import redact
from .storage import utc

log = logging.getLogger("collector")
REMOTE = "backup"
NOT_FOUND = 3  # rclone's exit code for a missing folder


class BackupError(Exception):
    pass


def remote_env(settings):
    """rclone reads its login from here, so the key is never on a command line or in a file."""
    return {
        "RCLONE_CONFIG": os.devnull,
        f"RCLONE_CONFIG_{REMOTE.upper()}_TYPE": "b2",
        f"RCLONE_CONFIG_{REMOTE.upper()}_ACCOUNT": settings.b2_key_id,
        f"RCLONE_CONFIG_{REMOTE.upper()}_KEY": settings.b2_key,
    }


def rclone(settings, *args, missing_ok=False):
    try:
        done = subprocess.run(["rclone", *args], env={**os.environ, **remote_env(settings)},
                              capture_output=True, text=True, timeout=3 * 3600)
    except FileNotFoundError:
        raise BackupError("rclone is not installed") from None
    except subprocess.TimeoutExpired:
        raise BackupError("backup took more than 3 hours") from None
    if done.returncode == NOT_FOUND and missing_ok:
        return ""
    if done.returncode:
        detail = done.stderr.strip().splitlines()[-1:] or ["no details"]
        raise BackupError(f"rclone {args[0]} failed: {redact(detail[0], settings.secrets)[:300]}")
    return done.stdout


def upload(settings, storage):
    rclone(settings, "copy", str(storage.root), f"{REMOTE}:{settings.b2_bucket}",
           "--filter", "- *.partial", "--filter", "+ /raw/**", "--filter", "+ /errors/**",
           "--filter", "- *", "--immutable", "--fast-list", "--transfers", "8")


def upload_log(settings, storage, now):
    """Once a day, in seven weekday slots, so a damaged copy cannot replace every good one."""
    last = storage.query("SELECT MAX(finished_epoch) FROM backups WHERE log_copied = 1")[0][0]
    if last and utc(last).date() == utc(now).date():
        return False
    plain, packed = storage.root / "log-copy.db.partial", storage.root / "log-copy.gz.partial"
    try:
        plain.unlink(missing_ok=True)
        storage.copy_database(plain)
        with open(plain, "rb") as source, gzip.open(packed, "wb") as target:
            shutil.copyfileobj(source, target)
        rclone(settings, "copyto", str(packed),
               f"{REMOTE}:{settings.b2_bucket}/log/attempts-{utc(now):%a}.db.gz")
    finally:
        plain.unlink(missing_ok=True)
        packed.unlink(missing_ok=True)
    return True


def sha1(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha1").hexdigest()


def remote_files(settings, folder):
    """{name: (size, sha1)} as reported by the backup storage itself."""
    listing = rclone(settings, "lsjson", f"{REMOTE}:{settings.b2_bucket}/{folder}",
                     "--files-only", "--hash", "--no-modtime", missing_ok=True)
    found = {}
    for item in json.loads(listing or "[]"):
        hashes = {name.lower().replace("-", ""): value
                  for name, value in (item.get("Hashes") or {}).items()}
        found[item["Name"]] = (item["Size"], hashes.get("sha1"))
    return found


def remove_old(settings, storage, now):
    """Returns (removed, not_verified)."""
    oldest_kept = utc(now).date() - timedelta(days=settings.keep_days)
    current = storage.last(STATIC_SCHEDULE, outcome="ok", kept_only=True)
    removed = unverified = 0
    for day_folder in sorted([*storage.root.glob("raw/*/*"), *storage.root.glob("errors/*/*")]):
        try:
            if date.fromisoformat(day_folder.name) >= oldest_kept:
                continue
        except ValueError:
            continue  # not a date folder, so leave it alone
        folder = storage.relative(day_folder)
        remote = None
        for path in sorted(day_folder.iterdir()):
            if path.suffix == ".partial" or (current and storage.relative(path) == current["path"]):
                continue  # the newest schedule stays, to compare tonight's download with
            if remote is None:
                remote = remote_files(settings, folder)
            if remote.get(path.name) == (path.stat().st_size, sha1(path)):
                path.unlink()
                removed += 1
            else:
                unverified += 1
                log.error("kept %s: its backup is missing or different", storage.relative(path))
        if not any(day_folder.iterdir()):
            day_folder.rmdir()
    return removed, unverified


def run(settings, storage):
    if not settings.backup_ready:
        log.error("backup is not set up: fill in the B2_ settings")
        return 2
    now = time.time()
    row = {"ok": 0, "log_copied": 0, "removed": 0, "error": None}
    try:
        upload(settings, storage)
        row["log_copied"] = int(upload_log(settings, storage, now))
        row["removed"], unverified = remove_old(settings, storage, now)
        if unverified:
            raise BackupError(f"{unverified} old files could not be verified, so they were kept")
        row["ok"] = 1
    except (BackupError, OSError, ValueError) as exc:
        row["error"] = redact(str(exc), settings.secrets)[:500]
    storage.log_backup(finished_epoch=time.time(), **row)
    if not row["ok"]:
        log.error("backup failed: %s", row["error"])
        return 1
    log.info("backup ok, removed %d old local files", row["removed"])
    if settings.backup_ping_url:
        ping(settings.backup_ping_url)
    return 0

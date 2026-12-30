"""Downloads the static schedule once a night and keeps each version that changed."""
import hashlib
import logging
import os
import time
import zipfile
import zlib
from datetime import datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from . import http
from .config import STATIC_SCHEDULE
from .storage import utc

log = logging.getLogger("collector")

OTTAWA = ZoneInfo("America/Toronto")
WINDOW_END_HOUR = 2                      # midnight to 2 am, Ottawa time
RETRY_WAITS = (300, 600, 1200, 1800)     # seconds; the last one repeats
REQUIRED = {"stops.txt", "trips.txt", "stop_times.txt"}
MAX_UNZIPPED = 5_000_000_000


def in_window(epoch):
    return datetime.fromtimestamp(epoch, OTTAWA).hour < WINDOW_END_HOUR


def ottawa_date(epoch):
    return datetime.fromtimestamp(epoch, OTTAWA).date()


def content_hash(path):
    """Hash the files inside the zip, so re-zipping the same data is not a new version."""
    digest = hashlib.sha256()
    with zipfile.ZipFile(path) as archive:
        entries = sorted(archive.infolist(), key=lambda entry: entry.filename)
        missing = REQUIRED - {entry.filename for entry in entries}
        if missing:
            raise zipfile.BadZipFile(f"missing {', '.join(sorted(missing))}")
        if sum(entry.file_size for entry in entries) > MAX_UNZIPPED:
            raise zipfile.BadZipFile("unexpectedly large when unzipped")
        for entry in entries:
            digest.update(f"{entry.filename}\0{entry.file_size}\0".encode())
            with archive.open(entry) as content:  # also checks each file for damage
                while chunk := content.read(1 << 20):
                    digest.update(chunk)
    return digest.hexdigest()


def fetch_once(settings, storage):
    started, clock = time.time(), time.monotonic()
    row = {"feed": STATIC_SCHEDULE, "fetched_at": utc(started).isoformat(timespec="milliseconds"),
           "fetched_epoch": started, "outcome": "ok"}
    folder = storage.path_for("raw", STATIC_SCHEDULE, started, "x").parent
    partial = folder / f"{int(started * 1000)}.zip.partial"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _download(settings, storage, started, partial, row)
    except http.NetworkError as exc:
        row.update(outcome="network_error", error=str(exc)[:500])
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError) as exc:
        row.update(outcome="invalid", error=f"not a valid schedule: {exc}"[:500])
    except OSError as exc:
        row.update(outcome="storage_error", error=f"{type(exc).__name__}: {exc}"[:500])
    finally:
        partial.unlink(missing_ok=True)
        if folder.exists() and not any(folder.iterdir()):
            folder.rmdir()  # no empty date folders on days without a new version
    row["duration_ms"] = round((time.monotonic() - clock) * 1000)
    storage.log(**row)
    level = logging.INFO if row["outcome"] == "ok" else logging.WARNING
    log.log(level, "%s %s status=%s received_bytes=%s duplicate=%s kept=%s error=%s", STATIC_SCHEDULE,
            row["outcome"], row.get("http_status"), row.get("size_bytes"),
            row.get("duplicate"), row.get("path"), row.get("error"))
    return row


def _download(settings, storage, started, partial, row):
    with open(partial, "wb") as out:
        reply = http.get(settings.static_url, settings.timeout, out=out,
                         max_bytes=1_000_000_000, total_timeout=900)
        out.flush()
        os.fsync(out.fileno())
    row.update(http_status=reply.status, size_bytes=reply.size)
    if reply.status != 200:
        row.update(outcome="http_error", error=f"HTTP {reply.status}")
        return
    try:  # the closest thing the zip has to a feed timestamp
        modified = parsedate_to_datetime(reply.headers.get("Last-Modified"))
        row["feed_timestamp"] = int(modified.timestamp())
    except (TypeError, ValueError):
        pass
    with open(partial, "rb") as saved:
        digest = hashlib.sha256()
        while chunk := saved.read(1 << 20):
            digest.update(chunk)
    row["sha256"] = digest.hexdigest()
    row["content_hash"] = content_hash(partial)

    kept = storage.last(STATIC_SCHEDULE, outcome="ok", kept_only=True)
    if (kept and kept["content_hash"] == row["content_hash"]
            and (storage.root / kept["path"]).exists()):
        same = kept["sha256"] == row["sha256"]
        row.update(duplicate=1, duplicate_reason="same_bytes" if same else "same_contents")
        return
    path = storage.path_for("raw", STATIC_SCHEDULE, started, f"{row['content_hash'][:12]}.zip")
    os.replace(partial, path)
    row.update(duplicate=0, duplicate_reason=None, stored_bytes=reply.size,
               path=storage.relative(path))


def is_due(now, storage):
    """Due if it is between midnight and 2 am and today's download has not succeeded."""
    if not in_window(now):
        return False
    done = storage.last(STATIC_SCHEDULE, outcome="ok")
    return not done or ottawa_date(done["fetched_epoch"]) != ottawa_date(now)


def run(settings, storage, stop):
    failures, retry_at = 0, 0.0
    while not stop.wait(30):
        try:
            now = time.time()
            if not in_window(now):
                failures, retry_at = 0, 0.0
            elif now >= retry_at and is_due(now, storage):
                if fetch_once(settings, storage)["outcome"] == "ok":
                    failures, retry_at = 0, 0.0
                    continue
                retry_at = time.time() + RETRY_WAITS[min(failures, len(RETRY_WAITS) - 1)]
                failures += 1
        except Exception:
            log.exception("schedule download could not be recorded")
            retry_at = time.time() + RETRY_WAITS[-1]

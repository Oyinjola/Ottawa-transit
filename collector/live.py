"""Fetches one live feed every interval, saving each response untouched."""
import hashlib
import logging
import time

from . import http
from .gtfsrt import InvalidFeed, feed_timestamp
from .redact import redact
from .storage import utc

log = logging.getLogger("collector")

ERROR_WAIT_MAX = 300      # ordinary errors: 1, 2, 4, then every 5 minutes
REFUSED_WAIT_MAX = 900    # rate limits and refused keys: 2, 4, 8, then every 15 minutes
RETRY_AFTER_MAX = 86_400  # never sleep longer than a day, whatever the server says
REFUSED = (401, 403, 429)


def next_slot(now, interval):
    """Fetches line up with the clock (every whole minute), so they never drift."""
    return (int(now // interval) + 1) * interval


def backoff_seconds(failures, status, interval):
    if status in REFUSED:
        return max(interval, min(interval * 2 ** min(failures, 10), REFUSED_WAIT_MAX))
    return max(interval, min(interval * 2 ** min(failures - 1, 10), ERROR_WAIT_MAX))


def fetch_once(feed, settings, storage):
    """Make one request, save the response, log the attempt. Returns the logged row."""
    started, clock = time.time(), time.monotonic()
    row = {"feed": feed, "fetched_at": utc(started).isoformat(timespec="milliseconds"),
           "fetched_epoch": started, "outcome": "ok"}
    try:
        reply = http.get(settings.live_urls[feed], settings.timeout, key=settings.key)
        row.update(http_status=reply.status, size_bytes=reply.size,
                   sha256=hashlib.sha256(reply.body).hexdigest())
        _keep(feed, reply, row, settings, storage, started)
    except http.NetworkError as exc:
        row.update(outcome="network_error", error=str(exc))
    except OSError as exc:
        row.update(outcome="storage_error", error=f"{type(exc).__name__}: {exc}")
    row["duration_ms"] = round((time.monotonic() - clock) * 1000)
    if row.get("error"):
        row["error"] = redact(row["error"], settings.secrets)[:500]
    storage.log(**row)
    level = logging.INFO if row["outcome"] == "ok" else logging.WARNING
    log.log(level, "%s %s status=%s received_bytes=%s stored_bytes=%s feed_time=%s "
            "duplicate=%s error=%s",
            feed, row["outcome"], row.get("http_status"), row.get("size_bytes"),
            row.get("stored_bytes"), row.get("feed_timestamp"), row.get("duplicate"),
            row.get("error"))
    return row


def _keep(feed, reply, row, settings, storage, started):
    if settings.key and settings.key.encode() in reply.body:
        row.update(outcome="invalid", error="response repeated the key back, so it was not saved")
        return
    if reply.status != 200:
        row.update(outcome="http_error", error=f"HTTP {reply.status}")
        wait = http.retry_after_seconds(reply.headers, started)
        if wait is not None:
            row["retry_at"] = started + min(wait, RETRY_AFTER_MAX)
        path = storage.path_for("errors", feed, started, f"http-{reply.status}.gz")
    else:
        try:
            stamp = feed_timestamp(reply.body)
            row["feed_timestamp"] = stamp
            path = storage.path_for("raw", feed, started, f"feed-{stamp or 'none'}.pb.gz")
        except InvalidFeed as exc:
            row.update(outcome="invalid", error=f"not a valid feed: {exc}")
            path = storage.path_for("errors", feed, started, "invalid.gz")

    if row["outcome"] == "ok":
        previous = storage.last(feed, outcome="ok")
        reason = None
        if previous and previous["sha256"] == row["sha256"]:
            reason = "same_bytes"
        elif previous and stamp and previous["feed_timestamp"] == stamp:
            reason = "same_feed_timestamp"
        row.update(duplicate=int(reason is not None), duplicate_reason=reason)
    row["stored_bytes"] = storage.save_gzip(path, reply.body)
    row["path"] = storage.relative(path)


def wait_until(target, stop):
    """Sleep until a clock time. Returns True if we were asked to stop."""
    while (left := target - time.time()) > 0:
        if stop.wait(min(left, 30)):
            return True
    return stop.is_set()


def run(feed, settings, storage, stop):
    failures = 0
    last = storage.last(feed)
    # A restart must not cut short a wait that the server asked for.
    target = next_slot(max(time.time(), (last and last["retry_at"]) or 0), settings.interval)
    while not wait_until(target, stop):
        status = retry_at = None
        try:
            row = fetch_once(feed, settings, storage)
            ok, status, retry_at = row["outcome"] == "ok", row.get("http_status"), row.get("retry_at")
        except Exception:  # e.g. the disk is full and even the log cannot be written
            log.exception("%s attempt could not be recorded", feed)
            ok = False
        if ok:
            failures = 0
            target = next_slot(max(time.time(), target), settings.interval)
            continue
        failures += 1
        # Aim for the clock slot that is `wait` after this one.
        target += backoff_seconds(failures, status, settings.interval)
        target = max(target, next_slot(max(time.time(), retry_at or 0), settings.interval))
        log.warning("%s failed %d time(s) in a row, next try at %s", feed, failures,
                    utc(target).strftime("%H:%M:%SZ"))

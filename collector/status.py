"""Prints a health report. Reads only what is on disk, so it needs no key or network."""
import os
import shutil
import time
from datetime import datetime, timedelta

from .config import STATIC_SCHEDULE
from .schedule import OTTAWA, WINDOW_END_HOUR
from .storage import Storage

DAY = 86_400
BACKUP_STALE = 6 * 3600
STALE_INTERVALS = 5  # a feed needs attention after this many intervals without success


def size(count):
    for unit in ("B", "KB", "MB"):
        if count < 1000:
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1000
    return f"{count:.2f} GB"


def ago(seconds):
    if seconds < 120:
        return f"{seconds:.0f} seconds ago"
    if seconds < 7200:
        return f"{seconds / 60:.0f} minutes ago"
    if seconds < 2 * DAY:
        return f"{seconds / 3600:.0f} hours ago"
    return f"{seconds / DAY:.0f} days ago"


def moment(epoch, now):
    local = datetime.fromtimestamp(epoch, OTTAWA)
    return f"{local:%Y-%m-%d %H:%M:%S} Ottawa time ({ago(max(0, now - epoch))})"


def snapshot_counts(storage, feed, since, now):
    """(expected, missing) clock slots since a time.

    Counts from the first start, using the interval in force at the time. Time when
    the collector was switched off counts as missing.
    """
    runs = storage.query("SELECT started_epoch, interval_seconds FROM runs ORDER BY id")
    expected = found = 0
    for index, (started, interval) in enumerate(runs):
        ended = runs[index + 1][0] if index + 1 < len(runs) else now - interval
        first = int(max(started, since) // interval) + 1
        last = int(ended // interval)  # the current slot may still be in progress
        if last < first:
            continue
        expected += last - first + 1
        found += storage.query(
            "SELECT COUNT(DISTINCT CAST(fetched_epoch / ? AS INTEGER)) FROM attempts"
            " WHERE feed = ? AND outcome = 'ok' AND fetched_epoch >= ? AND fetched_epoch < ?",
            (interval, feed, first * interval, (last + 1) * interval))[0][0]
    return expected, expected - found


def missed_nights(storage, now):
    """(expected, missed) schedule downloads, counting only finished midnight-2 am windows."""
    first = storage.query("SELECT MIN(started_epoch) FROM runs")[0][0]
    if first is None:
        return 0, 0
    day = datetime.fromtimestamp(first, OTTAWA).date() + timedelta(days=1)
    today = datetime.fromtimestamp(now, OTTAWA)
    final = today.date() if today.hour >= WINDOW_END_HOUR else today.date() - timedelta(days=1)
    done = {datetime.fromtimestamp(row[0], OTTAWA).date() for row in storage.query(
        "SELECT fetched_epoch FROM attempts WHERE feed = ? AND outcome = 'ok'",
        (STATIC_SCHEDULE,))}
    nights = [day + timedelta(days=n) for n in range(max(0, (final - day).days + 1))]
    return len(nights), sum(night not in done for night in nights)


def folder_size(folder):
    """Space really taken on disk, which is a bit more than the sum of file sizes."""
    total = 0
    for parent, _, names in os.walk(folder):
        for name in names:
            try:
                info = os.stat(os.path.join(parent, name))
            except FileNotFoundError:
                continue  # a temporary file that was just renamed
            total += info.st_blocks * 512 if hasattr(info, "st_blocks") else info.st_size
    return total


def counts(storage, feed, since):
    return storage.query(
        "SELECT COALESCE(SUM(outcome = 'ok'), 0) AS ok, COALESCE(SUM(outcome != 'ok'), 0) AS failed,"
        " COALESCE(SUM(duplicate), 0) AS duplicates FROM attempts"
        " WHERE feed = ? AND fetched_epoch >= ?", (feed, since))[0]


def monthly_estimate(settings, storage, now):
    """Average stored size over the last 7 days, scaled to 30 days."""
    total, samples = 0, []
    for feed in settings.live_urls:
        average, count = storage.query(
            "SELECT AVG(stored_bytes), COUNT(*) FROM attempts"
            " WHERE feed = ? AND outcome = 'ok' AND fetched_epoch >= ?", (feed, now - 7 * DAY))[0]
        if not count:
            return None
        total += average * 30 * DAY / settings.interval
        samples.append(count)
    total += storage.query(
        "SELECT COALESCE(SUM(stored_bytes), 0) FROM attempts"
        " WHERE feed = ? AND fetched_epoch >= ?", (STATIC_SCHEDULE, now - 30 * DAY))[0][0]
    return total, min(samples)


def _last_lines(storage, feed, now):
    success, latest = storage.last(feed, outcome="ok"), storage.last(feed)
    lines = [f"  Last success:  {moment(success['fetched_epoch'], now) if success else 'never'}"]
    if latest and latest["outcome"] != "ok":
        lines.append(f"  Last attempt:  FAILED {moment(latest['fetched_epoch'], now)}")
        lines.append(f"                 {latest['error']}")
    return success, lines


def _backup_lines(settings, storage, now, lines):
    if not settings.backup_ready:
        lines += ["backup", "  Not set up", ""]
        return []
    done = storage.query("SELECT * FROM backups WHERE ok = 1 ORDER BY id DESC LIMIT 1")
    latest = storage.query("SELECT * FROM backups ORDER BY id DESC LIMIT 1")
    removed = storage.query("SELECT COALESCE(SUM(removed), 0) FROM backups")[0][0]
    lines += ["backup",
              f"  Last success:  {moment(done[0]['finished_epoch'], now) if done else 'never'}"]
    if latest and not latest[0]["ok"]:
        lines.append(f"  Last attempt:  FAILED {latest[0]['error']}")
    lines += [f"  Old local files removed after checking: {removed}", ""]
    if not done or now - done[0]["finished_epoch"] > BACKUP_STALE:
        return ["no successful backup in the last 6 hours"]
    return []


def report(settings, storage, now):
    """Return (healthy, text)."""
    lines, problems = [], []
    started = storage.query("SELECT COUNT(*) FROM runs")[0][0] > 0
    for feed in settings.live_urls:
        lines.append(feed)
        success, last_lines = _last_lines(storage, feed, now)
        lines += last_lines
        limit = STALE_INTERVALS * settings.interval
        if not success or now - success["fetched_epoch"] > limit:
            problems.append(f"{feed}: no successful fetch in the last {limit // 60} minutes")
        for label, since in (("Last 24 hours:", now - DAY), ("All time:", 0)):
            row = counts(storage, feed, since)
            expected, missing = snapshot_counts(storage, feed, since, now)
            gaps = f"{missing} of {expected} missing" if started else "missing: n/a"
            lines.append(f"  {label:<15}{row['ok']} saved, {gaps}, "
                         f"{row['duplicates']} duplicates, {row['failed']} failed")
        lines.append("")

    lines.append(STATIC_SCHEDULE)
    lines += _last_lines(storage, STATIC_SCHEDULE, now)[1]
    versions = storage.query("SELECT COUNT(*) FROM attempts WHERE feed = ? AND path IS NOT NULL",
                             (STATIC_SCHEDULE,))[0][0]
    nights, missed = missed_nights(storage, now)
    lines.append(f"  Versions kept: {versions}")
    lines.append(f"  Nights missed: {missed} of {nights}")
    lines.append("")

    problems += _backup_lines(settings, storage, now, lines)
    lines.append("disk")
    for feed in [*settings.live_urls, STATIC_SCHEDULE]:
        lines.append(f"  {feed + ':':<19}{size(folder_size(storage.root / 'raw' / feed))}")
    total, free = folder_size(storage.root), shutil.disk_usage(storage.root).free
    lines.append(f"  {'Total used:':<19}{size(total)} (with log and error responses)")
    lines.append(f"  {'Free on disk:':<19}{size(free)}")
    estimate = monthly_estimate(settings, storage, now)
    if estimate:
        lines.append(f"  {'30-day estimate:':<19}{size(estimate[0])}"
                     f" (average of {estimate[1]} snapshots per feed)")
        if estimate[1] < DAY / settings.interval:
            lines.append("                     Rough: based on less than one full day")
        if free < estimate[0]:
            problems.append("less than 30 days of disk space left")
    if not started:
        lines += ["", "Missing snapshots are counted once 'python -m collector run' has started."]
    lines += ["", *(f"NEEDS ATTENTION: {problem}" for problem in problems)] if problems else [
        "", "All good"]
    return not problems, "\n".join(lines)


def show(settings):
    if not (settings.data_dir / "attempts.db").exists():
        print(f"Nothing collected yet in {settings.data_dir}")
        return 1
    healthy, text = report(settings, Storage(settings.data_dir), time.time())
    print(text)
    return 0 if healthy else 1

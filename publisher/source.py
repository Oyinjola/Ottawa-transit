"""Finds the collector's newest files. Read-only: it opens files and never writes there."""
import gzip
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

OTTAWA = ZoneInfo("America/Toronto")


def newest(root, feed, suffix):
    """The most recent finished file for a feed, or None."""
    folder = root / "raw" / feed
    if not folder.is_dir():
        return None
    for day in sorted((d for d in folder.iterdir() if d.is_dir()), reverse=True):
        names = [p.name for p in day.iterdir() if p.name.endswith(suffix)]
        if names:
            return day / max(names)
    return None


def read(path):
    with gzip.open(path) as source:
        return source.read()


def fetched_date(path):
    """The Ottawa date of a snapshot, from its file name."""
    stamp = datetime.strptime(path.name.split(".")[0], "%Y%m%dT%H%M%S")
    return stamp.replace(tzinfo=timezone.utc).astimezone(OTTAWA).date().isoformat()


def dates_on_disk(root, feed):
    """Every Ottawa date that has data. Only the last two weeks are still on the server."""
    dates = set()
    for path in (root / "raw" / feed).glob("*/*.pb.gz"):
        try:
            dates.add(fetched_date(path))
        except ValueError:
            continue
    return dates

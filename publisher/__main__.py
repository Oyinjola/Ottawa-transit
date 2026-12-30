"""Commands:

python -m publisher run            send updates to the website until stopped
python -m publisher once           send one update, to test the settings
python -m publisher files FOLDER   write the files to a folder instead of sending them
"""
import argparse
import gzip
import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from collector.gtfsrt import InvalidFeed

from . import build, source
from .decode import decode
from .schedule import Schedule
from .send import SendError, send

log = logging.getLogger("publisher")
INTERVAL = 60
OFFSET = 12            # seconds past the minute, just after the collector's fetch
MAX_WAIT = 600         # after repeated failures


class Publisher:
    def __init__(self, data_dir, state_dir, deliver):
        self.data, self.deliver = Path(data_dir), deliver
        self.days_file = Path(state_dir) / "days.json"
        self.schedule, self.schedule_path, self.stops_sent = Schedule(), None, None
        self.days = self._load_days() | source.dates_on_disk(self.data, "vehicle_positions")

    def _load_days(self):
        try:
            return set(json.loads(self.days_file.read_text()))
        except (FileNotFoundError, ValueError):
            return set()

    def _add_day(self, path):
        """Remembered here because the collector removes old files after two weeks."""
        before = len(self.days)
        self.days.add(source.fetched_date(path))
        if len(self.days) != before or not self.days_file.exists():
            partial = self.days_file.with_suffix(".partial")
            partial.write_text(json.dumps(sorted(self.days)))
            os.replace(partial, self.days_file)

    def _refresh_schedule(self):
        path = source.newest(self.data, "static_schedule", ".zip")
        if path and path != self.schedule_path:
            try:
                self.schedule = Schedule(path)
                log.info("using schedule %s", path.name)
            except Exception as exc:  # keep the previous names if a new file is unreadable
                log.error("could not read schedule %s: %s", path.name, type(exc).__name__)
            self.schedule_path = path

    def _send(self, name, content):
        text = json.dumps(content, separators=(",", ":"), ensure_ascii=False)
        self.deliver(name, gzip.compress(text.encode(), 6, mtime=0))

    def update(self):
        self._refresh_schedule()
        if self.schedule.stops and self.stops_sent != self.schedule_path:
            self._send("stops", build.stops(self.schedule))
            self.stops_sent = self.schedule_path
        positions = source.newest(self.data, "vehicle_positions", ".pb.gz")
        if positions:
            self._add_day(positions)
            feed_time, entities = decode(source.read(positions))
            self._send("live", build.live(feed_time, entities, self.schedule, self.days, time.time()))
        trips = source.newest(self.data, "trip_updates", ".pb.gz")
        if trips:
            feed_time, entities = decode(source.read(trips))
            self._send("arrivals", build.arrivals(feed_time, entities, self.schedule, time.time()))
        return bool(positions)


def next_time(now, failures):
    """The next update: every minute, or less often while uploads keep failing."""
    wait = min(INTERVAL * 2 ** min(failures, 5), MAX_WAIT) if failures > 1 else INTERVAL
    return ((now - OFFSET) // INTERVAL) * INTERVAL + OFFSET + wait


def run(publisher, stop):
    failures = 0
    while not stop.is_set():
        try:
            publisher.update()
            if failures:
                log.info("updates are working again")
            failures = 0
        except (SendError, InvalidFeed, OSError, EOFError, ValueError) as exc:
            failures += 1
            log.warning("update %d failed: %s: %s", failures, type(exc).__name__, exc)
        stop.wait(max(1, next_time(time.time(), failures) - time.time()))


def website():
    url, token = os.environ.get("APP_URL", "").rstrip("/"), os.environ.get("UPLOAD_TOKEN", "")
    parts = urlsplit(url)
    if not (parts.scheme == "https" or parts.hostname in ("127.0.0.1", "localhost")):
        raise SystemExit("Setup problem: APP_URL must be the website's https:// address")
    if len(token) < 32 or not token.isalnum():
        raise SystemExit("Setup problem: UPLOAD_TOKEN is missing or too short")
    return lambda name, packed: send(url, token, name, packed)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m publisher", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "once", "files"])
    parser.add_argument("folder", nargs="?")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    data = os.environ.get("DATA_DIR", "data")
    if args.command == "files":
        if not args.folder:
            parser.error("files needs a folder")
        out = Path(args.folder)
        out.mkdir(parents=True, exist_ok=True)
        publisher = Publisher(data, out, lambda name, packed: (
            out / f"{name}.json").write_bytes(gzip.decompress(packed)))
        return 0 if publisher.update() else 1
    publisher = Publisher(data, os.environ.get("STATE_DIR", "."), website())
    if args.command == "once":
        try:
            if publisher.update():
                print("ok, the website has the newest data")
                return 0
            print("nothing collected yet")
        except SendError as exc:
            print(f"upload failed: {exc}")
        return 1
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    run(publisher, stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())

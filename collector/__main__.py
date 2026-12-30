"""Commands:

python -m collector run        collect until stopped
python -m collector once       fetch each live feed once, to test the key
python -m collector schedule   download the static schedule now
python -m collector status     show health, gaps, duplicates and disk use
"""
import argparse
import logging
import os
import signal
import sys
import threading
import time

from . import live, schedule, status
from .config import STATIC_SCHEDULE, ConfigError, load_settings
from .redact import RedactingFormatter
from .storage import Storage

try:
    import fcntl
except ImportError:  # Windows, used for development only
    fcntl = None

log = logging.getLogger("collector")


def setup_logging(key):
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter(key))
    log.handlers[:] = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False


def take_lock(data_dir):
    """Stop two collectors writing to the same folder. Released if the process dies."""
    handle = open(data_dir / "collector.lock", "w")
    if fcntl:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ConfigError("Another collector is already running on this data folder") from None
    return handle


def run(settings, storage):
    lock = take_lock(settings.data_dir)
    storage.remove_partials()
    storage.log_run(time.time(), settings.interval)
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    workers = [threading.Thread(target=live.run, name=feed, daemon=True,
                                args=(feed, settings, storage, stop))
               for feed in settings.live_urls]
    workers.append(threading.Thread(target=schedule.run, name=STATIC_SCHEDULE, daemon=True,
                                    args=(settings, storage, stop)))
    log.info("collecting every %d seconds into %s", settings.interval, settings.data_dir)
    for worker in workers:
        worker.start()
    while not stop.wait(5):
        dead = [worker.name for worker in workers if not worker.is_alive()]
        if dead:  # exit with an error so the system restarts everything cleanly
            log.error("worker stopped unexpectedly: %s", ", ".join(dead))
            return 1
    log.info("stopping")
    for worker in workers:
        worker.join(timeout=settings.timeout)
    lock.close()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m collector", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "once", "schedule", "status"])
    command = parser.parse_args(argv).command
    try:
        settings = load_settings(need_key=command in ("run", "once"))
        if command == "status":
            return status.show(settings)
        setup_logging(settings.key)
        os.umask(0o027)  # collected files are not readable by other users on the server
        storage = Storage(settings.data_dir)
        if command == "run":
            return run(settings, storage)
        if command == "once":
            rows = [live.fetch_once(feed, settings, storage) for feed in settings.live_urls]
        else:
            rows = [schedule.fetch_once(settings, storage)]
        return 0 if all(row["outcome"] == "ok" for row in rows) else 1
    except ConfigError as exc:
        print(f"Setup problem: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

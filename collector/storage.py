"""Raw files on disk, plus a SQLite log with one row per attempt."""
import gzip
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY,
    feed TEXT NOT NULL,
    fetched_at TEXT NOT NULL,       -- UTC, when the request started
    fetched_epoch REAL NOT NULL,    -- same moment, as Unix seconds
    duration_ms INTEGER NOT NULL,
    outcome TEXT NOT NULL,          -- ok, http_error, network_error, invalid, storage_error
    http_status INTEGER,
    size_bytes INTEGER,             -- as received
    stored_bytes INTEGER,           -- on disk; empty if nothing was kept
    feed_timestamp INTEGER,         -- the feed's own time, Unix seconds
    duplicate INTEGER,              -- 1, 0, or empty when the attempt failed
    duplicate_reason TEXT,          -- same_bytes, same_feed_timestamp, same_contents
    sha256 TEXT,                    -- of the response exactly as received
    content_hash TEXT,              -- schedule only: hash of the files inside the zip
    path TEXT,                      -- relative to the data folder
    error TEXT,
    retry_at REAL                   -- set when the server told us how long to wait
);
CREATE TABLE IF NOT EXISTS runs (   -- each time the collector started, to work out gaps
    id INTEGER PRIMARY KEY,
    started_epoch REAL NOT NULL,
    interval_seconds INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS backups (   -- one row per backup attempt
    id INTEGER PRIMARY KEY,
    finished_epoch REAL NOT NULL,
    ok INTEGER NOT NULL,
    log_copied INTEGER NOT NULL,       -- 1 if this run also backed up this database
    removed INTEGER NOT NULL,          -- old local files deleted after checking the backup
    error TEXT
);
CREATE INDEX IF NOT EXISTS attempts_feed_time ON attempts (feed, fetched_epoch);
"""


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc)


class Storage:
    def __init__(self, data_dir):
        self.root = Path(data_dir)
        self.db_path = self.root / "attempts.db"
        self.root.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def log(self, **row):
        columns = ", ".join(row)
        marks = ", ".join(f":{name}" for name in row)
        with closing(self._connect()) as db, db:
            db.execute(f"INSERT INTO attempts ({columns}) VALUES ({marks})", row)

    def log_run(self, started, interval):
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO runs (started_epoch, interval_seconds) VALUES (?, ?)",
                       (started, interval))

    def log_backup(self, **row):
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO backups (finished_epoch, ok, log_copied, removed, error)"
                       " VALUES (:finished_epoch, :ok, :log_copied, :removed, :error)", row)

    def copy_database(self, target):
        """A consistent copy, safe to take while the collector is writing."""
        with closing(self._connect()) as db, closing(sqlite3.connect(target)) as copy:
            db.backup(copy)

    def query(self, sql, args=()):
        with closing(self._connect()) as db:
            return db.execute(sql, args).fetchall()

    def last(self, feed, outcome=None, kept_only=False):
        """The newest attempt for a feed, or None."""
        sql, args = "SELECT * FROM attempts WHERE feed = ?", [feed]
        if outcome:
            sql, args = sql + " AND outcome = ?", args + [outcome]
        if kept_only:
            sql += " AND path IS NOT NULL"
        with closing(self._connect()) as db:
            return db.execute(sql + " ORDER BY id DESC LIMIT 1", args).fetchone()

    def path_for(self, folder, feed, epoch, suffix):
        """e.g. raw/trip_updates/2026-12-30/20261230T184500.123Z_feed-1798656290.pb.gz"""
        when = utc(epoch)
        stamp = when.strftime("%Y%m%dT%H%M%S.") + f"{when.microsecond // 1000:03d}Z"
        return self.root / folder / feed / when.strftime("%Y-%m-%d") / f"{stamp}_{suffix}"

    def save_gzip(self, path, body):
        """Compress and write. A crash can never leave a half-written final file."""
        packed = gzip.compress(body, compresslevel=6, mtime=0)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".partial")
        try:
            with open(partial, "wb") as out:
                out.write(packed)
                out.flush()
                os.fsync(out.fileno())
            os.replace(partial, path)
        except OSError:
            partial.unlink(missing_ok=True)  # do not leave junk behind on a full disk
            raise
        return len(packed)

    def relative(self, path):
        return path.relative_to(self.root).as_posix()

    def remove_partials(self):
        """Clear leftovers from a crash. Call only while holding the run lock."""
        for path in self.root.rglob("*.partial"):
            path.unlink(missing_ok=True)

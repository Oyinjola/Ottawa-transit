from datetime import datetime

from collector import status
from collector.__main__ import main
from collector.config import STATIC_SCHEDULE, TRIP_UPDATES
from collector.config import VEHICLE_POSITIONS as FEED

T0 = 1_798_654_800  # a whole minute


def add(storage, when, feed=FEED, outcome="ok", **extra):
    storage.log(**{"feed": feed, "fetched_at": "x", "fetched_epoch": when, "duration_ms": 1,
                   "outcome": outcome, "duplicate": 0, "stored_bytes": 1000, **extra})


def test_counts_gaps_failures_and_downtime(storage):
    storage.log_run(T0 - 30, 60)
    for minute in (0, 1, 2, 5, 6):            # 3 and 4 never happened
        add(storage, T0 + minute * 60 + 0.4)
    add(storage, T0 + 7 * 60, outcome="http_error", duplicate=None)
    storage.log_run(T0 + 10 * 60 - 5, 60)     # restarted: 8 and 9 were lost
    add(storage, T0 + 10 * 60)
    now = T0 + 11 * 60 + 5                    # minute 11 is still in progress
    assert status.snapshot_counts(storage, FEED, 0, now) == (11, 5)
    assert status.snapshot_counts(storage, FEED, T0 + 4 * 60 + 1, now) == (6, 3)


def test_two_fetches_in_one_slot_do_not_hide_a_gap(storage):
    storage.log_run(T0 - 30, 60)
    add(storage, T0)
    add(storage, T0 + 20)
    assert status.snapshot_counts(storage, FEED, 0, T0 + 125) == (2, 1)


def test_interval_change_uses_the_interval_of_each_run(storage):
    storage.log_run(T0 - 1, 60)
    for minute in range(5):
        add(storage, T0 + minute * 60)
    storage.log_run(T0 + 299, 120)
    for slot in (300, 420, 540):              # T0 + 300 is a two-minute mark
        add(storage, T0 + slot + (0 if (T0 + slot) % 120 == 0 else 60))
    expected, missing = status.snapshot_counts(storage, FEED, 0, T0 + 299 + 120 * 4)
    assert missing == 0 and expected == 8


def test_missed_schedule_nights(storage):
    def at(day, hour):
        return datetime(2026, 12, day, hour, tzinfo=status.OTTAWA).timestamp()
    storage.log_run(at(26, 15), 60)
    add(storage, at(27, 0), STATIC_SCHEDULE)
    add(storage, at(28, 0), STATIC_SCHEDULE, outcome="network_error")
    assert status.missed_nights(storage, at(28, 1)) == (1, 0)   # window still open
    assert status.missed_nights(storage, at(29, 12)) == (3, 2)


def test_report_when_healthy(settings, storage):
    storage.log_run(T0 - 30, 60)
    for feed, stored in ((FEED, 1000), (TRIP_UPDATES, 9000)):
        add(storage, T0, feed, stored_bytes=stored)
        add(storage, T0 + 60, feed, stored_bytes=stored, duplicate=1)
    healthy, text = status.report(settings, storage, T0 + 125)
    assert healthy and "All good" in text
    assert "2 saved, 0 of 2 missing, 1 duplicates, 0 failed" in text
    assert "432.0 MB" in text                 # 10,000 bytes x 43,200 minutes
    assert "Rough" in text and settings.key not in text


def test_report_flags_a_stalled_feed(settings, storage):
    storage.log_run(T0 - 30, 60)
    for feed in (FEED, TRIP_UPDATES):
        add(storage, T0, feed)
    add(storage, T0 + 60, FEED, outcome="http_error", error="HTTP 503")
    healthy, text = status.report(settings, storage, T0 + 3600)
    assert not healthy
    assert "NEEDS ATTENTION: vehicle_positions" in text and "HTTP 503" in text


def test_command_needs_no_key_and_creates_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "none"))
    assert main(["status"]) == 1
    assert "Nothing collected yet" in capsys.readouterr().out
    assert not (tmp_path / "none").exists()

import gzip
import logging
import re
import threading
import time

import pytest
from conftest import FAKE_KEY, make_feed

from collector import live
from collector.__main__ import setup_logging
from collector.config import VEHICLE_POSITIONS as FEED


def files(settings, folder):
    return [p for p in (settings.data_dir / folder).rglob("*") if p.is_file()]


def test_saves_response_unchanged_with_both_times(server, settings, storage):
    body = make_feed(1798656290)
    server.reply(body)
    row = live.fetch_once(FEED, settings, storage)
    [path] = files(settings, "raw")
    assert gzip.decompress(path.read_bytes()) == body
    assert re.fullmatch(
        r"raw/vehicle_positions/\d{4}-\d\d-\d\d/\d{8}T\d{6}\.\d{3}Z_feed-1798656290\.pb\.gz",
        row["path"])
    logged = storage.last(FEED)
    assert logged["fetched_at"].endswith("+00:00")
    assert (logged["outcome"], logged["http_status"], logged["size_bytes"],
            logged["feed_timestamp"], logged["duplicate"], logged["error"]) == (
            "ok", 200, len(body), 1798656290, 0, None)
    headers = {name.lower(): value for name, value in server.requests[0][1].items()}
    assert headers["ocp-apim-subscription-key"] == FAKE_KEY


def test_duplicates_are_marked_and_still_saved(server, settings, storage):
    for body in (make_feed(100), make_feed(100), make_feed(100, vehicles=9), make_feed(160)):
        server.reply(body)
    rows = []
    for _ in range(4):
        rows.append(live.fetch_once(FEED, settings, storage))
        time.sleep(0.005)
    assert [r["duplicate_reason"] for r in rows] == [
        None, "same_bytes", "same_feed_timestamp", None]
    assert [r["duplicate"] for r in rows] == [0, 1, 1, 0]
    assert len(files(settings, "raw")) == 4


@pytest.mark.parametrize("status", [401, 404, 429, 500, 503])
def test_http_errors_are_logged_and_kept_apart(server, settings, storage, status):
    server.reply(b'{"message": "no"}', status)
    row = live.fetch_once(FEED, settings, storage)
    assert (row["outcome"], row["http_status"]) == ("http_error", status)
    assert not files(settings, "raw")
    assert gzip.decompress(files(settings, "errors")[0].read_bytes()) == b'{"message": "no"}'


def test_error_page_with_status_200_is_not_treated_as_data(server, settings, storage):
    server.reply(b"<html>Down for maintenance</html>")
    assert live.fetch_once(FEED, settings, storage)["outcome"] == "invalid"
    assert not files(settings, "raw") and files(settings, "errors")


def test_cut_off_download_is_an_error(server, settings, storage):
    body = make_feed()
    server.reply(body, Content_Length=str(len(body) + 50))
    row = live.fetch_once(FEED, settings, storage)
    assert row["outcome"] == "network_error" and not files(settings, "raw")


def test_server_unreachable(server, settings, storage):
    server.server.shutdown()
    server.server.server_close()
    row = live.fetch_once(FEED, settings, storage)
    assert row["outcome"] == "network_error" and "refused" in row["error"].lower()


def test_full_disk_is_logged_and_leaves_no_partial_file(server, settings, storage, monkeypatch):
    server.reply(make_feed())

    def full(*args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr("collector.storage.os.fsync", full)
    assert live.fetch_once(FEED, settings, storage)["outcome"] == "storage_error"
    assert not files(settings, "raw")


def test_retry_after_is_recorded(server, settings, storage):
    server.reply(b"slow down", 429, Retry_After="600")
    row = live.fetch_once(FEED, settings, storage)
    assert row["retry_at"] == pytest.approx(time.time() + 600, abs=5)


def test_key_never_reaches_files_or_logs(server, settings, storage, capsys):
    setup_logging([FAKE_KEY])
    try:
        server.reply(f"you sent {FAKE_KEY}".encode(), 401)
        server.reply(b"", 302, Location=f"{server.url}/elsewhere?k={FAKE_KEY}")
        server.reply(make_feed())
        for _ in range(3):
            live.fetch_once(FEED, settings, storage)
        try:
            raise ValueError(f"Invalid header value {FAKE_KEY}")
        except ValueError:
            logging.getLogger("collector").exception("crash")
    finally:
        logging.getLogger("collector").handlers.clear()
    output = "".join(capsys.readouterr())
    assert "[hidden]" in output and FAKE_KEY not in output
    for path in settings.data_dir.rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            assert FAKE_KEY.encode() not in raw
            if path.suffix == ".gz":
                assert FAKE_KEY.encode() not in gzip.decompress(raw)
    # The redirect was not followed, so the key was not sent anywhere else.
    assert [path for path, _ in server.requests] == ["/vp"] * 3


def test_slots_follow_the_clock():
    assert live.next_slot(120.0, 60) == 180
    assert live.next_slot(179.9, 60) == 180


def test_backoff_grows_and_is_capped():
    assert [live.backoff_seconds(n, 500, 60) for n in range(1, 6)] == [60, 120, 240, 300, 300]
    assert [live.backoff_seconds(n, 429, 60) for n in range(1, 6)] == [120, 240, 480, 900, 900]
    assert live.backoff_seconds(1, None, 600) == 600  # never faster than normal


def drive(monkeypatch, settings, storage, start, outcomes):
    """Run the loop on a fake clock; returns the time of each attempt."""
    clock, times, stop = [start], [], threading.Event()
    monkeypatch.setattr(live.time, "time", lambda: clock[0])

    def fake_wait(target, _stop):
        clock[0] = max(clock[0], target)
        return len(times) == len(outcomes)

    def fake_fetch(*_):
        times.append(clock[0] - start)
        clock[0] += 1.5  # requests take time, but must not cause drift
        result = outcomes[len(times) - 1]
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(live, "wait_until", fake_wait)
    monkeypatch.setattr(live, "fetch_once", fake_fetch)
    live.run(FEED, settings, storage, stop)
    return times


OK = {"outcome": "ok"}
BAD = {"outcome": "http_error", "http_status": 500}


def test_loop_fetches_once_per_interval_without_drift(monkeypatch, settings, storage):
    assert drive(monkeypatch, settings, storage, 6000, [OK] * 4) == [60, 120, 180, 240]


def test_loop_backs_off_then_returns_to_normal(monkeypatch, settings, storage):
    times = drive(monkeypatch, settings, storage, 6000,
                  [OK, BAD, BAD, OSError("disk full"), OK, OK])
    assert times == [60, 120, 180, 300, 540, 600]


def test_loop_obeys_retry_after(monkeypatch, settings, storage):
    limited = {"outcome": "http_error", "http_status": 429, "retry_at": 6000 + 60 + 1000}
    assert drive(monkeypatch, settings, storage, 6000, [limited, OK]) == [60, 1080]


def test_restart_does_not_cut_a_server_requested_wait_short(monkeypatch, settings, storage):
    storage.log(feed=FEED, fetched_at="x", fetched_epoch=6000, duration_ms=1,
                outcome="http_error", http_status=429, retry_at=9000)
    assert drive(monkeypatch, settings, storage, 6000, [OK]) == [3060]

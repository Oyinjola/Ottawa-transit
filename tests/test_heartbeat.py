import time
from dataclasses import replace

import pytest

from collector import heartbeat
from collector.__main__ import main
from collector.config import TRIP_UPDATES, VEHICLE_POSITIONS


def add(storage, feed, age, outcome="ok"):
    storage.log(feed=feed, fetched_at="x", fetched_epoch=time.time() - age, duration_ms=1,
                outcome=outcome)


@pytest.fixture
def settings(settings, server):
    server.reply(b"OK")
    return replace(settings, collection_ping_url=f"{server.url}/ping-secret")


def test_pings_when_both_feeds_are_fresh(settings, storage, server):
    add(storage, VEHICLE_POSITIONS, 40)
    add(storage, TRIP_UPDATES, 100)
    assert heartbeat.beat(settings, storage) == 0
    assert [path for path, _ in server.requests] == ["/ping-secret"]


def test_no_ping_when_one_feed_has_stopped(settings, storage, server):
    add(storage, VEHICLE_POSITIONS, 40)
    add(storage, TRIP_UPDATES, 900)
    add(storage, TRIP_UPDATES, 10, outcome="http_error")
    assert heartbeat.beat(settings, storage) == 1
    assert not server.requests


def test_no_ping_before_anything_was_collected(settings, storage, server):
    assert heartbeat.beat(settings, storage) == 1
    assert not server.requests


def test_check_lists_missing_settings_without_values(monkeypatch, capsys):
    monkeypatch.setenv("OC_TRANSPO_KEY", "fake-key-for-tests")
    assert main(["check"]) == 2
    output = capsys.readouterr().out
    assert "ok       OC_TRANSPO_KEY" in output and "MISSING  BACKUP_PING_URL" in output
    assert "fake-key" not in output

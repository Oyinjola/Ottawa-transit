import io
import zipfile
from datetime import datetime

import pytest

from collector import schedule
from collector.config import STATIC_SCHEDULE


def make_zip(trips="t1", year=2026, names=("stops.txt", "trips.txt", "stop_times.txt")):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.writestr(zipfile.ZipInfo(name, (year, 1, 1, 0, 0, 0)),
                             trips if name == "trips.txt" else name)
    return out.getvalue()


def kept(settings):
    return sorted((settings.data_dir / "raw" / STATIC_SCHEDULE).rglob("*.*"))


def test_only_changed_versions_are_kept(server, settings, storage):
    first, rezipped, changed = make_zip(), make_zip(year=2027), make_zip("t2")
    assert first != rezipped
    for body in (first, first, rezipped, changed):
        server.reply(body, Last_Modified="Wed, 23 Dec 2026 23:29:58 GMT")
    rows = [schedule.fetch_once(settings, storage) for _ in range(4)]
    assert [r["duplicate_reason"] for r in rows] == [None, "same_bytes", "same_contents", None]
    assert {p.read_bytes() for p in kept(settings)} == {first, changed}
    assert len(kept(settings)) == 2
    assert rows[0]["feed_timestamp"] == 1798068598


def test_key_is_not_sent_for_the_schedule(server, settings, storage):
    server.reply(make_zip())
    schedule.fetch_once(settings, storage)
    assert "ocp-apim-subscription-key" not in {h.lower() for h in server.requests[0][1]}


@pytest.mark.parametrize("body, status, outcome", [
    (b"<html>oops</html>", 200, "invalid"),
    (make_zip()[:-40], 200, "invalid"),
    (make_zip(names=("stops.txt",)), 200, "invalid"),
    (b"gone", 503, "http_error"),
])
def test_bad_downloads_are_logged_and_not_kept(server, settings, storage, body, status, outcome):
    server.reply(body, status)
    assert schedule.fetch_once(settings, storage)["outcome"] == outcome
    assert storage.last(STATIC_SCHEDULE)["error"]
    assert not kept(settings)


def ottawa(*parts, fold=0):
    return datetime(*parts, tzinfo=schedule.OTTAWA, fold=fold).timestamp()


@pytest.mark.parametrize("when, expected", [
    (ottawa(2026, 12, 30, 23, 59), False),
    (ottawa(2026, 12, 31, 0, 0), True),
    (ottawa(2026, 12, 31, 1, 59), True),
    (ottawa(2026, 12, 31, 2, 0), False),
    (ottawa(2026, 7, 1, 0, 30), True),               # summer time
    (ottawa(2026, 11, 1, 1, 30, fold=1), True),      # clocks go back
    (ottawa(2027, 3, 14, 3, 0), False),              # clocks go forward
])
def test_download_window_is_ottawa_time(when, expected):
    assert schedule.in_window(when) is expected


def test_one_success_per_ottawa_day(storage):
    now = ottawa(2026, 12, 31, 0, 30)

    def log(when, outcome):
        storage.log(feed=STATIC_SCHEDULE, fetched_at="x", fetched_epoch=when,
                    duration_ms=1, outcome=outcome)
    assert schedule.is_due(now, storage)
    log(ottawa(2026, 12, 30, 0, 30), "ok")
    log(now, "network_error")
    assert schedule.is_due(now, storage)       # yesterday's success does not count
    log(now, "ok")
    assert not schedule.is_due(now + 60, storage)

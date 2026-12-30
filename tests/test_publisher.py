import gzip
import json
import zipfile

import pytest
from google.transit import gtfs_realtime_pb2

from collector.gtfsrt import InvalidFeed
from publisher import __main__ as app
from publisher import build
from publisher.decode import decode
from publisher.schedule import Schedule, tidy
from publisher.send import SendError, send

NOW = 1_798_661_400
TOKEN = "t0ken" * 8


@pytest.fixture
def zip_path(tmp_path):
    path = tmp_path / "s.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("routes.txt", "route_id,route_short_name,route_long_name,route_type,"
                         "route_color,route_text_color\n7-300,7,Carleton <> St-Laurent,3,0057B8,FFFFFF\n"
                         "1-300,1,Blair,0,D30F1D,FFFFFF\n")
        archive.writestr("trips.txt", "route_id,trip_id,trip_headsign\n7-300,T1,Carleton ~ U\n")
        archive.writestr("stops.txt", "stop_id,stop_code,stop_name,stop_lat,stop_lon,location_type\n"
                         "S1,3000,HURDMAN A,45.4,-75.7,0\nS2,3000,HURDMAN B,45.4,-75.7,0\n"
                         "S3,3000,HURDMAN,45.4,-75.7,1\nS4,0007,DE NIVERVILLE / MCGILL,45.3,-75.6,\n")
    return path


def feed():
    message = gtfs_realtime_pb2.FeedMessage()
    message.header.gtfs_realtime_version = "2.0"
    message.header.timestamp = NOW - 40
    return message


def bus(message, number, lat=45.41, lon=-75.69, **trip):
    vehicle = message.entity.add(id=f"e{number}").vehicle
    vehicle.vehicle.id = str(number)
    vehicle.position.latitude, vehicle.position.longitude = lat, lon
    for name, value in trip.items():
        setattr(vehicle.trip, name, value)
    return vehicle


def test_decoder_matches_official_library():
    message = feed()
    vehicle = bus(message, 4501, trip_id="T1", route_id="7")
    vehicle.position.bearing, vehicle.timestamp = 271.5, NOW - 55
    update = message.entity.add(id="u").trip_update
    update.trip.trip_id = "T1"
    stop = update.stop_time_update.add(stop_id="S1", stop_sequence=3)
    stop.arrival.delay, stop.arrival.time = -90, NOW + 300
    message.entity.add(id="gone", is_deleted=True)
    when, entities = decode(message.SerializeToString())
    assert when == NOW - 40 and len(entities) == 2
    got = entities[0]["vehicle"]
    assert (got["trip"]["trip_id"], got["position"]["bearing"], got["time"]) == ("T1", 271.5, NOW - 55)
    assert got["position"]["lat"] == pytest.approx(45.41, abs=1e-5)
    assert entities[1]["trip_update"]["stops"][0]["arrival"] == {"delay": -90, "time": NOW + 300}


@pytest.mark.parametrize("body", [b"", b"<html>", feed().SerializeToString()[:-3]])
def test_decoder_rejects_broken_files(body):
    with pytest.raises(InvalidFeed):
        decode(body)


def test_live_buses(zip_path):
    message = feed()
    bus(message, 1, trip_id="T1").timestamp = NOW - 50
    bus(message, 2, route_id="7")               # trip not in the schedule
    bus(message, 3, route_id="999-1")           # route not in the schedule
    bus(message, 4)                             # no route
    bus(message, 5, lat=0, lon=0)               # no position
    result = build.live(*decode(message.SerializeToString()), Schedule(zip_path),
                        {"2026-12-31", "2026-12-30"}, NOW)
    rows = {row[0]: row[4:] for row in result["buses"]}
    assert rows == {"1": ["7", "Carleton / U", NOW - 50], "2": ["7", None, NOW - 40],
                    "3": ["999", None, NOW - 40], "4": [None, None, NOW - 40]}
    assert result["routes"]["7"]["color"] == "0057B8" and not result["routes"]["7"]["train"]
    assert result["days"] == ["2026-12-30", 2]
    assert all(row[3] is None for row in result["buses"])  # a missing direction is not "north"


def test_arrivals_use_only_times_in_the_feed(zip_path):
    message = feed()
    update = message.entity.add(id="a").trip_update
    update.trip.trip_id = "T1"
    for stop_id, offset in (("S1", 300), ("S2", -600), ("S4", 3 * 3600)):
        update.stop_time_update.add(stop_id=stop_id).arrival.time = NOW + offset
    update.stop_time_update.add(stop_id="S5").arrival.delay = 60    # no time given
    skipped = update.stop_time_update.add(stop_id="S6")
    skipped.schedule_relationship, skipped.arrival.time = 1, NOW + 60
    canceled = message.entity.add(id="b").trip_update
    canceled.trip.trip_id, canceled.trip.schedule_relationship = "T1", 3
    canceled.stop_time_update.add(stop_id="S1").arrival.time = NOW + 30
    result = build.arrivals(*decode(message.SerializeToString()), Schedule(zip_path), NOW)
    assert result["stops"] == {"S1": [[NOW + 300, "7", 0]]}
    assert result["places"] == ["Carleton / U"]


def test_stops_are_grouped_by_the_number_on_the_sign(zip_path):
    assert Schedule(zip_path).stops == [
        ["0007", "De Niverville / McGill", 45.3, -75.6, ["S4"]],
        ["3000", "Hurdman", 45.4, -75.7, ["S1", "S2"]]]


def test_names():
    assert tidy("ST. LAURENT / O'CONNOR") == "St. Laurent / O'Connor"
    assert tidy("Tunney's Pasture") == "Tunney's Pasture"


@pytest.fixture
def data(tmp_path, zip_path):
    root = tmp_path / "data"
    message = feed()
    bus(message, 1, trip_id="T1")
    for name in ("raw/vehicle_positions/2026-12-31/20261231T030000.000Z_feed-1.pb.gz",  # Dec 30 here
                 "raw/vehicle_positions/2026-12-31/20261231T120000.000Z_feed-2.pb.gz",
                 "raw/trip_updates/2026-12-31/20261231T120000.000Z_feed-2.pb.gz"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(gzip.compress(message.SerializeToString()))
    (root / "raw/vehicle_positions/2026-12-31/20261231T130000.000Z_x.pb.gz.partial").write_bytes(b"x")
    schedule = root / "raw/static_schedule/2026-12-31/20261231T050000.000Z_x.zip"
    schedule.parent.mkdir(parents=True)
    schedule.write_bytes(zip_path.read_bytes())
    return root


def test_publishes_newest_data_and_never_touches_the_collectors_files(data, tmp_path):
    before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in data.rglob("*")}
    sent = []
    state = tmp_path / "state"
    state.mkdir()
    publisher = app.Publisher(data, state, lambda name, body: sent.append(
        (name, json.loads(gzip.decompress(body)))))
    assert publisher.update() and publisher.update()
    assert [name for name, _ in sent] == ["stops", "live", "arrivals", "live", "arrivals"]
    assert sent[1][1]["days"] == ["2026-12-30", 2]
    assert {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in data.rglob("*")} == before
    # The day count survives the collector's two-week cleanup.
    (data / "raw/vehicle_positions/2026-12-31/20261231T030000.000Z_feed-1.pb.gz").unlink()
    assert len(app.Publisher(data, state, None).days) == 2


def test_nothing_collected_yet(tmp_path):
    assert app.Publisher(tmp_path, tmp_path, None).update() is False


def test_upload_and_refusal(server):
    server.reply(b"{}")
    server.reply(b"no", 401)
    send(server.url, TOKEN, "live", b"body")
    with pytest.raises(SendError) as error:
        send(server.url, TOKEN, "live", b"body")
    assert "token does not match" in str(error.value) and TOKEN not in str(error.value)


def test_updates_slow_down_after_failures():
    base = NOW - NOW % 60 + app.OFFSET
    assert [app.next_time(base + 1, n) - base for n in (0, 1, 2, 3, 9)] == [60, 60, 240, 480, 600]


def test_loop_survives_errors(monkeypatch):
    class Broken:
        calls = 0

        def update(self):
            self.calls += 1
            raise SendError("HTTP 503")
    broken, stop = Broken(), app.threading.Event()
    monkeypatch.setattr(stop, "wait", lambda _: broken.calls >= 3 and stop.set())
    app.run(broken, stop)
    assert broken.calls == 3


@pytest.mark.parametrize("env", [{}, {"APP_URL": "http://example.com", "UPLOAD_TOKEN": TOKEN},
                                 {"APP_URL": "https://example.com", "UPLOAD_TOKEN": "short"}])
def test_bad_settings_stop_with_a_plain_message(monkeypatch, env):
    for name in ("APP_URL", "UPLOAD_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match="Setup problem"):
        app.website()

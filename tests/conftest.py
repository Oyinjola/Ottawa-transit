import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from google.transit import gtfs_realtime_pb2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collector.config import TRIP_UPDATES, VEHICLE_POSITIONS, Settings
from collector.storage import Storage

FAKE_KEY = "fake-key-for-tests-0123456789"


@pytest.fixture(autouse=True)
def no_real_settings(monkeypatch, tmp_path):
    """Tests must never pick up a real key or a real .env."""
    monkeypatch.delenv("OC_TRANSPO_KEY", raising=False)
    monkeypatch.setenv("COLLECTOR_ENV_FILE", str(tmp_path / "no-such.env"))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")


def make_feed(timestamp=1798656290, vehicles=3):
    message = gtfs_realtime_pb2.FeedMessage()
    message.header.gtfs_realtime_version = "2.0"
    if timestamp is not None:
        message.header.timestamp = timestamp
    for number in range(vehicles):
        entity = message.entity.add(id=str(number))
        entity.vehicle.position.latitude = 45.4 + number / 100
        entity.vehicle.position.longitude = -75.7
    return message.SerializeToString()


class FakeServer:
    """Replies with whatever is queued; the last reply repeats."""

    def __init__(self):
        self.replies, self.requests = [], []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fake.requests.append((self.path, dict(self.headers)))
                reply = fake.replies.pop(0) if len(fake.replies) > 1 else fake.replies[0]
                status, body, headers = reply
                self.send_response(status)
                self.send_header("Content-Length", headers.pop("Content-Length", str(len(body))))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def do_PUT(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.do_GET()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def reply(self, body=b"", status=200, **headers):
        named = {name.replace("_", "-"): value for name, value in headers.items()}
        self.replies.append((status, body, named))


@pytest.fixture
def server():
    fake = FakeServer()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def settings(server, tmp_path):
    return Settings(
        key=FAKE_KEY,
        live_urls={VEHICLE_POSITIONS: f"{server.url}/vp", TRIP_UPDATES: f"{server.url}/tu"},
        static_url=f"{server.url}/GTFSExport.zip",
        interval=60, timeout=2, data_dir=tmp_path / "data",
    )


@pytest.fixture
def storage(settings):
    return Storage(settings.data_dir)

"""Runs the real program as a separate process against the fake server."""
import os
import signal
import subprocess
import sys
import time

import pytest
from conftest import FAKE_KEY, make_feed

from collector.config import PROJECT_DIR, TRIP_UPDATES, VEHICLE_POSITIONS


def start(command, server, tmp_path, key=FAKE_KEY):
    env_file = tmp_path / "test.env"
    env_file.write_text(
        f"OC_TRANSPO_KEY={key}\nDATA_DIR={tmp_path / 'data'}\nFETCH_INTERVAL_SECONDS=15\n"
        f"VEHICLE_POSITIONS_URL={server.url}/vp\nTRIP_UPDATES_URL={server.url}/tu\n")
    return subprocess.Popen(
        [sys.executable, "-m", "collector", command], cwd=PROJECT_DIR, text=True,
        env={**os.environ, "COLLECTOR_ENV_FILE": str(env_file)},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def test_once_fetches_each_feed_and_hides_the_key(server, tmp_path):
    server.reply(make_feed())
    process = start("once", server, tmp_path)
    output, _ = process.communicate(timeout=20)
    assert process.returncode == 0, output
    assert VEHICLE_POSITIONS in output and TRIP_UPDATES in output
    assert FAKE_KEY not in output


def test_missing_key_gives_a_plain_message(server, tmp_path):
    process = start("run", server, tmp_path, key="")
    output, _ = process.communicate(timeout=20)
    assert process.returncode == 2
    assert "OC_TRANSPO_KEY is empty" in output and "Traceback" not in output


@pytest.mark.skipif(os.name == "nt", reason="Linux only")
def test_recovers_after_being_killed(server, tmp_path):
    server.reply(make_feed())
    running = []

    def wait_for_requests(count):
        deadline = time.time() + 25
        while len(server.requests) < count and time.time() < deadline:
            time.sleep(0.1)
        assert len(server.requests) >= count
    try:
        running.append(start("run", server, tmp_path))
        wait_for_requests(2)
        second = start("run", server, tmp_path)
        running.append(second)
        output, _ = second.communicate(timeout=20)
        assert second.returncode == 2 and "already running" in output

        running[0].kill()  # like a crash or a power cut
        running[0].wait()
        leftover = tmp_path / "data" / "raw" / "half.pb.gz.partial"
        leftover.write_bytes(b"half")
        seen = len(server.requests)
        third = start("run", server, tmp_path)
        running.append(third)
        wait_for_requests(seen + 2)
        assert not leftover.exists()
        third.send_signal(signal.SIGTERM)
        output, _ = third.communicate(timeout=20)
        assert third.returncode == 0 and "stopping" in output
    finally:
        for process in running:
            if process.poll() is None:
                process.kill()
            process.stdout.close()

"""Uses the real rclone with a local folder standing in for Backblaze."""
import gzip
import shutil
import sqlite3
import time
from dataclasses import replace

import pytest
from conftest import make_feed

from collector import backup, status
from collector.config import STATIC_SCHEDULE, TRIP_UPDATES, ConfigError, load_settings

pytestmark = pytest.mark.skipif(not shutil.which("rclone"), reason="rclone is not installed")
DAY = 86_400


@pytest.fixture
def cloud(tmp_path, settings, monkeypatch):
    folder = tmp_path / "cloud"
    folder.mkdir()
    monkeypatch.setattr(backup, "remote_env", lambda _: {
        "RCLONE_CONFIG": "/dev/null", "RCLONE_CONFIG_BACKUP_TYPE": "alias",
        "RCLONE_CONFIG_BACKUP_REMOTE": str(folder)})
    return folder / "my-bucket"


@pytest.fixture
def settings(settings):
    return replace(settings, b2_bucket="my-bucket", b2_key_id="fake-id-0001", b2_key="fake-b2-secret")


def save(storage, days_old, folder="raw"):
    path = storage.path_for(folder, TRIP_UPDATES, time.time() - days_old * DAY, "feed-1.pb.gz")
    storage.save_gzip(path, make_feed(1000 + days_old))
    return path


def test_copies_everything_and_removes_only_old_files(settings, storage, cloud):
    paths = {days: save(storage, days) for days in (0, 1, 13, 14, 15, 40)}
    old_error = save(storage, 20, "errors")
    before = {days: path.read_bytes() for days, path in paths.items()}
    assert backup.run(settings, storage) == 0
    for days, path in paths.items():
        assert (cloud / storage.relative(path)).read_bytes() == before[days]
        assert path.exists() == (days <= 14)
    assert not old_error.exists() and (cloud / storage.relative(old_error)).exists()
    assert not paths[40].parent.exists()
    row = storage.query("SELECT * FROM backups")[0]
    assert (row["ok"], row["removed"], row["log_copied"]) == (1, 3, 1)
    assert backup.run(settings, storage) == 0          # a second run is harmless
    assert (cloud / storage.relative(paths[40])).exists()  # and never deletes backups


@pytest.mark.parametrize("damage", ["changed", "missing", "everything missing"])
def test_file_is_kept_when_the_backup_does_not_match(settings, storage, cloud, monkeypatch, damage):
    path = save(storage, 30)
    backup.upload(settings, storage)
    copy = cloud / storage.relative(path)
    if damage == "changed":                            # same size, different contents
        data = bytearray(copy.read_bytes())
        data[-1] ^= 1
        copy.chmod(0o600)
        copy.write_bytes(data)
    elif damage == "missing":
        copy.unlink()
    else:
        shutil.rmtree(copy.parent)
    monkeypatch.setattr(backup, "upload", lambda *_: None)
    assert backup.run(settings, storage) == 1
    assert path.exists()
    assert "could not be verified" in storage.query("SELECT error FROM backups")[0][0]


def test_storage_without_checksums_never_leads_to_deletion(settings, storage, cloud, monkeypatch):
    path = save(storage, 30)
    monkeypatch.setattr(backup, "remote_files",
                        lambda *_: {path.name: (path.stat().st_size, None)})
    assert backup.run(settings, storage) == 1 and path.exists()


def test_nothing_is_deleted_if_the_upload_fails(settings, storage, cloud, monkeypatch):
    path = save(storage, 30)

    def fail(*_):
        raise backup.BackupError("offline")
    monkeypatch.setattr(backup, "upload", fail)
    assert backup.run(settings, storage) == 1 and path.exists()


def test_current_schedule_is_never_removed(settings, storage, cloud):
    paths = []
    for days in (60, 30):
        when = time.time() - days * DAY
        path = storage.path_for("raw", STATIC_SCHEDULE, when, "x.zip")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"zip %d" % days)
        storage.log(feed=STATIC_SCHEDULE, fetched_at="x", fetched_epoch=when, duration_ms=1,
                    outcome="ok", path=storage.relative(path))
        paths.append(path)
    assert backup.run(settings, storage) == 0
    assert [path.exists() for path in paths] == [False, True]


def test_log_backup_opens_and_runs_once_a_day(settings, storage, cloud, tmp_path):
    storage.log_run(1, 60)
    backup.run(settings, storage)
    [packed] = (cloud / "log").iterdir()
    restored = tmp_path / "restored.db"
    restored.write_bytes(gzip.decompress(packed.read_bytes()))
    assert sqlite3.connect(restored).execute("SELECT COUNT(*) FROM runs").fetchone() == (1,)
    backup.run(settings, storage)
    assert [r[0] for r in storage.query("SELECT log_copied FROM backups")] == [1, 0]
    assert not list(storage.root.glob("*.partial"))
    assert not (cloud / "collector.lock").exists() and not (cloud / "attempts.db").exists()


def test_failure_message_hides_the_key(settings, storage, monkeypatch, tmp_path):
    fake = tmp_path / "rclone"
    fake.write_text('#!/bin/sh\necho "bad key $RCLONE_CONFIG_BACKUP_KEY" >&2\nexit 1\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    assert backup.run(settings, storage) == 1
    assert storage.query("SELECT error FROM backups")[0][0].endswith("bad key [hidden]")


def test_status_reports_backups(settings, storage):
    now = time.time()
    storage.log_backup(finished_epoch=now - 7 * 3600, ok=1, log_copied=1, removed=5, error=None)
    _, text = status.report(settings, storage, now)
    assert "removed after checking: 5" in text and "no successful backup" in text


def test_fewer_than_14_days_is_refused(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("KEEP_LOCAL_DAYS=13")
    with pytest.raises(ConfigError, match="at least 14"):
        load_settings(env_file, {}, need_key=False)

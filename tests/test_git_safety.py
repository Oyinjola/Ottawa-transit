import shutil
import subprocess

import pytest

from collector.config import PROJECT_DIR

pytestmark = pytest.mark.skipif(
    not shutil.which("git") or not (PROJECT_DIR / ".git").exists(), reason="not a git checkout")


@pytest.mark.parametrize("path", [
    ".env", "data/attempts.db", "data/attempts.db-wal", "data/raw/trip_updates/2026-12-30/x.pb.gz",
    "data/errors/trip_updates/2026-12-30/x.gz", "data/raw/static_schedule/2026-12-30/x.zip",
])
def test_private_and_raw_files_are_ignored_by_git(path):
    assert subprocess.run(["git", "check-ignore", "-q", path], cwd=PROJECT_DIR).returncode == 0

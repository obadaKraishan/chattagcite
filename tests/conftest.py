"""Every test uses its own lock file, never the machine's shared one."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def private_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    lock = tmp_path / ".request.lock"
    monkeypatch.setenv("WIKIMEDIA_LOCK_FILE", str(lock))
    return lock

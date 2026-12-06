"""Every test uses its own lock file, never the machine's shared one, and leaves the process's
SIGTERM handler as it found it (a command's ``main`` installs its own)."""

import signal
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def private_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    lock = tmp_path / ".request.lock"
    monkeypatch.setenv("WIKIMEDIA_LOCK_FILE", str(lock))
    return lock


@pytest.fixture(autouse=True)
def term_handler_restored():
    before = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, before)

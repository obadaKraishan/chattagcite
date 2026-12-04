"""Smoke test: the package imports, and its version matches the installed package's metadata."""

from importlib.metadata import version

import chattagcite


def test_version() -> None:
    assert chattagcite.__version__ == "0.0.1"
    assert version("chattagcite") == chattagcite.__version__

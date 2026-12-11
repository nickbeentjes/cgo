"""Shared fixtures.

`cgo` is an extensionless single-file script, so it is loaded by path rather
than imported by name. Every test runs with HOME pointing at an empty temporary
directory, and with process spawning and exec replaced by functions that fail
the test: nothing here may touch the real home directory, run git or claude,
or reach the network.
"""

import importlib.machinery
import importlib.util
import os
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "cgo"


def _load_script():
    loader = importlib.machinery.SourceFileLoader("cgo", str(SCRIPT))
    spec = importlib.util.spec_from_loader("cgo", loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules["cgo"] = module  # dataclasses looks the module up while it loads
    sys.dont_write_bytecode, previous = True, sys.dont_write_bytecode
    try:
        loader.exec_module(module)  # must not start the UI: guarded by __main__
    finally:
        sys.dont_write_bytecode = previous
    return module


@pytest.fixture(scope="session")
def cgo():
    return _load_script()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty, isolated home directory."""
    directory = (tmp_path / "home").resolve()
    directory.mkdir()
    monkeypatch.setenv("HOME", str(directory))
    for name in list(os.environ):
        if name.startswith("CGO_"):
            monkeypatch.delenv(name)
    return directory


@pytest.fixture(autouse=True)
def isolation(cgo, home, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError(f"test tried to start a real process: {args!r}")

    monkeypatch.setattr(cgo.subprocess, "run", forbidden)
    monkeypatch.setattr(cgo.os, "execv", forbidden)

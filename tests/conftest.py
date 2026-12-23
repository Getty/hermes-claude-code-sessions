"""Shared test helpers.

`login_profile` is how the tests give a "remote" machine a noisy login shell: tests/fake_ssh
runs the command through `bash -lc` like the real remote line does, and that login shell reads
`$HOME/.bash_profile`. Every test that uses it has already pointed HOME at a throwaway directory
(never the real home); the fixture refuses to write anywhere else.
"""
import os
from pathlib import Path

import pytest

from fakes import stop_without_bash, write_lf


def pytest_sessionstart(session):
    """k107: Git for Windows bash is a precondition of a Windows run; without it, stop here with one message."""
    stop_without_bash()


@pytest.fixture
def login_profile(tmp_path):
    """Return `write(code)`: make `$HOME/.bash_profile` run the shell `code` on every login."""
    def write(code):
        home = Path(os.environ["HOME"]).resolve()
        assert tmp_path.resolve() in home.parents, "HOME is not a throwaway directory: %s" % home
        write_lf(home / ".bash_profile", code + "\n")
    return write


@pytest.fixture(autouse=True)
def _fresh_confirm_gate():
    """k50: the confirmation gate keeps previews and approval marks in process memory; every test starts
    without any. A package without the module yet (before k50) has nothing to forget."""
    try:
        from claude_code_sessions import confirm_gate
    except ImportError:
        yield
        return
    confirm_gate.reset()
    yield
    confirm_gate.reset()


@pytest.fixture(autouse=True)
def _fresh_overview():
    """k106: the overview (docs/architecture.md 6.9) keeps the last answer of every host, a viewer lease
    and a poll thread in process memory; every test starts without any. A package without the module
    yet has nothing to forget."""
    try:
        from claude_code_sessions import overview
    except ImportError:
        yield
        return
    overview.reset()
    yield
    overview.reset()


@pytest.fixture(autouse=True)
def _no_real_proof(monkeypatch):
    """k138: `here.reading` of a `localhost` starts a proof against ssh and this user's home. No test may
    start a real one: every test begins and ends without proofs, and a due proof is not run unless the
    test replaces `here._spawn` itself (with a fake ssh and a throwaway home). Live runs keep the thread."""
    try:
        from claude_code_sessions import here
    except ImportError:
        yield
        return
    here.reset()
    if not os.environ.get("HCCS_LIVE"):
        monkeypatch.setattr(here, "_spawn", lambda fn: None)
    yield
    here.reset()

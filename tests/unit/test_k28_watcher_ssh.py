"""k28: a running watcher takes a changed `ssh_command` setting over, without a restart.

Hermes saves a changed plugin setting without reloading the plugin, so the watcher that already
runs must use the new program for its next listing, poll and answer. The HermesHost is the real
one over a test ctx whose settings change mid-run; the Remote of the watcher is the one the tools
hand to `ensure` (`tools.remote_factory`). The calls that would go over ssh are recorded with the
Remote they got. No ssh, no model, no Claude session.
"""
import logging
import threading
import time
from types import SimpleNamespace

import pytest

from claude_code_sessions import permissions, sessions, tools, watcher
from claude_code_sessions.hermes_host import HermesHost
from claude_code_sessions.permissions import PermissionRequest
from claude_code_sessions.registry import Entry
from test_ssh_command import Ctx, home  # noqa: F401
from test_watcher import A_DONE, A_WORK, Store

HOST = "box1"
OLD = ["ssh-old"]
NEW = ["ssh-new", "-F", "cfg"]
ENTRY = Entry(name="alpha", host=HOST, path="/home/user/dev/alpha", description="d")


class Recorder:
    """The host as the watcher reaches it: every call with the Remote it came with."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []      # (kind, ssh, os, bash)
        self.requests = []
        self.listing = [A_WORK]

    def note(self, kind, remote):
        with self.lock:
            self.calls.append((kind, remote.ssh, remote.os, remote.bash))

    def of(self, kind, after=0):
        with self.lock:
            return [c for c in self.calls[after:] if c[0] == kind]

    def mark(self):
        with self.lock:
            return len(self.calls)

    def list_sessions(self, remote):
        self.note("list", remote)
        return list(self.listing)

    def pending(self, remote):
        self.note("poll", remote)
        with self.lock:
            return list(self.requests)

    def answer(self, remote, id, behavior, message=""):
        self.note("answer", remote)
        with self.lock:
            self.requests = [r for r in self.requests if r.id != id]


def wait_until(condition, what):
    deadline = time.monotonic() + 3
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail("timed out waiting for: %s" % what)
        time.sleep(0.01)


@pytest.fixture
def running(home, monkeypatch):
    """start(host_yaml) -> (settings, recorder): a watcher of box1 running with ssh_command OLD."""
    monkeypatch.setattr(watcher, "POLL_S", 0.01)
    monkeypatch.setattr(watcher, "SESSIONS_S", 0.02)
    recorder = Recorder()
    monkeypatch.setattr(sessions, "list_sessions", recorder.list_sessions)
    monkeypatch.setattr(permissions, "pending", recorder.pending)
    monkeypatch.setattr(permissions, "answer", recorder.answer)
    started = []

    def start(host_yaml="    commands: [claude]\n"):
        (home / "claude-code-sessions.yaml").write_text("hosts:\n  box1:\n" + host_yaml, encoding="utf-8")
        ctx = Ctx({"ssh_command": list(OLD)})
        ctx.state = Store()
        ctx.llm = SimpleNamespace(complete=lambda *a, **k: SimpleNamespace(text="allow: fits the task"))
        hermes = HermesHost(ctx)
        watcher.track(hermes.state, HOST, A_WORK.id, entry=ENTRY, task="make test", origin="")
        future = watcher.ensure(hermes, tools.remote_factory(hermes)(HOST))
        started.append((ctx, future))
        wait_until(lambda: recorder.of("list") and recorder.of("poll"), "the first listing and poll")
        assert recorder.of("list")[0][1] == tuple(OLD)
        return ctx.settings, recorder

    yield start
    recorder.listing = [A_DONE]   # the tracked session finished: the watcher ends itself
    for ctx, future in started:
        try:
            future.result(5)
        finally:
            for callback in ctx.unload:
                callback()


def change(settings, recorder, value):
    """Set ssh_command and wait until a pass that began afterwards has listed and polled."""
    settings["ssh_command"] = value
    mark = recorder.mark()
    wait_until(lambda: len(recorder.of("list", mark)) >= 3 and len(recorder.of("poll", mark)) >= 3,
               "three listings and polls after the change")
    return mark


@pytest.mark.parametrize("kind", ["list", "poll"])
def test_the_next_listing_and_poll_use_the_new_ssh_command(running, kind):
    settings, recorder = running()
    mark = change(settings, recorder, list(NEW))
    used = [ssh for _k, ssh, _os, _bash in recorder.of(kind, mark)]
    # at most one call was under way when the setting changed
    assert used[1:] == [tuple(NEW)] * len(used[1:]), used


def test_an_answer_after_the_change_uses_the_new_ssh_command(running):
    settings, recorder = running()
    mark = change(settings, recorder, list(NEW))
    with recorder.lock:
        recorder.requests.append(PermissionRequest(
            id="req-1", session_id=A_WORK.session_id, cwd=A_WORK.cwd, tool_name="Bash",
            tool_input={"command": "make test"}, suggestions=[]))
    wait_until(lambda: recorder.of("answer", mark), "the answer")
    assert recorder.of("answer", mark)[0][1] == tuple(NEW)


def test_an_invalid_new_value_falls_back_to_plain_ssh(running):
    """As `HermesHost.ssh_command` defines it; the watcher goes on."""
    settings, recorder = running()
    mark = change(settings, recorder, "ssh -F cfg")
    assert recorder.of("list", mark)[-1][1] == ("ssh",)
    assert recorder.of("poll", mark)[-1][1] == ("ssh",)


def test_a_windows_host_stays_one_after_the_change(running):
    """Guard: only the program changes."""
    bash = "C:/Program Files/Git/bin/bash.exe"
    settings, recorder = running("    commands: [claude]\n    os: windows\n    bash: %s\n" % bash)
    mark = change(settings, recorder, list(NEW))
    for _kind, _ssh, os_, bash_ in recorder.of("list", mark) + recorder.of("poll", mark):
        assert (os_, bash_) == ("windows", bash)


def test_an_invalid_value_is_warned_about_once_each_time_it_appears(home, caplog):
    """The watcher reads the setting on every pass."""
    ctx = Ctx({"ssh_command": "bad"})
    host = HermesHost(ctx)

    def warnings():
        return sum("ssh_command" in message for message in caplog.messages)

    try:
        with caplog.at_level(logging.WARNING):
            for _ in range(5):
                host.ssh_command()
            assert warnings() == 1
            ctx.settings["ssh_command"] = list(NEW)
            host.ssh_command()
            ctx.settings["ssh_command"] = "bad"
            host.ssh_command()
            host.ssh_command()
            assert warnings() == 2
    finally:
        for callback in ctx.unload:
            callback()

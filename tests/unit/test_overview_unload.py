"""Unloading the plugin ends the overview poll thread, also while a page still holds its lease (card k117).

A page left open after the plugin was switched off must not keep asking the hosts every TICK_S
(docs/architecture.md 6.9). The poll runs on its real daemon thread here, with a short tick and a fake
`sessions.list_sessions` that counts the questions: no ssh, no Claude session. The mechanism of the stop is the
worker's; the test only drives `HermesHost._unload` (through the `ctx.on_unload` callback Hermes calls) and
looks at the thread and at the questions.

Decisions of the test writer: the tick is 0.02 s and the bounded wait 3 s; a "quiet" check watches 0.3 s
(15 ticks) after the thread is gone.
"""
import threading
import time
from types import SimpleNamespace

import pytest

from claude_code_sessions import overview, sessions
from claude_code_sessions.hermes_host import HermesHost
from claude_code_sessions.remote import Remote

POLL_THREAD = "claude_code_sessions-overview"
REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: Pflegt die Distribution Alpha
"""


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class Ctx:
    """The part of Hermes' plugin context a HermesHost needs to load and unload."""
    plugin_id = "claude-code-sessions"

    def __init__(self):
        self.state = Store()
        self.unload_callbacks = []

    def get_config(self, key, default=None):
        return default

    def on_unload(self, callback):
        self.unload_callbacks.append(callback)

    def register_auxiliary_task(self, *args, **kwargs):
        pass


def poll_threads():
    return [t for t in threading.enumerate() if t.name == POLL_THREAD and t.is_alive()]


def wait_for(condition, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))   # k122: the HermesHost's registry is the watched one
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(REGISTRY, encoding="utf-8")
    deps = SimpleNamespace(hermes=SimpleNamespace(state=Store()), registry_path=path,
                           remote=lambda alias: Remote(host=alias))
    asked = []
    monkeypatch.setattr(sessions, "list_sessions", lambda remote: asked.append(remote.host) or [])
    monkeypatch.setattr(sessions, "remote_home", lambda remote: "/home/tester")
    monkeypatch.setattr(overview, "TICK_S", 0.02)
    ov = overview.for_deps(deps)
    ctxs = []

    def load():
        ctx = Ctx()
        ctxs.append(ctx)
        HermesHost(ctx)
        return ctx

    yield SimpleNamespace(ov=ov, asked=asked, load=load)
    for ctx in ctxs:   # no loop thread and no poll thread survives the test
        for callback in ctx.unload_callbacks:
            callback()
    while ov.wanted():
        ov.viewer_close()
        ov._touched = None
    wait_for(lambda: not poll_threads())


def unload(ctx):
    for callback in ctx.unload_callbacks:
        callback()


def hold(ov, how):
    if how == "viewer":
        ov.viewer_open()
    else:
        ov.touch()   # a GET; VIEWER_LEASE_S (60 s) outlasts the test


@pytest.mark.parametrize("how", ["viewer", "get"])
def test_unload_ends_the_poll_thread_while_the_lease_is_still_held(rig, how):
    ctx = rig.load()
    hold(rig.ov, how)
    assert wait_for(lambda: len(rig.asked) >= 2), "the poll did not start: the test proves nothing"
    assert poll_threads(), "no poll thread while a lease is held"
    assert rig.ov.wanted() is True

    unload(ctx)

    assert wait_for(lambda: not poll_threads()), "the poll thread still runs after the plugin was unloaded"
    settled = len(rig.asked)
    time.sleep(0.3)
    assert len(rig.asked) == settled, "the hosts are still asked after the plugin was unloaded"


@pytest.mark.parametrize("how", ["viewer", "get"])
def test_a_lease_after_a_fresh_load_polls_again(rig, how):
    ctx = rig.load()
    hold(rig.ov, "viewer")
    assert wait_for(lambda: len(rig.asked) >= 2)
    unload(ctx)
    assert wait_for(lambda: not poll_threads()), "the poll thread still runs after the plugin was unloaded"

    rig.load()   # the plugin is switched on again: a new HermesHost
    before = len(rig.asked)
    hold(rig.ov, how)

    assert wait_for(lambda: len(rig.asked) >= before + 2), "no poll after the plugin was loaded again"
    assert len(poll_threads()) == 1

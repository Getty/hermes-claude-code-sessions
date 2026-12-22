"""k146 (1) and (2): the watcher's failure log and a doubt that is judged while its session goes away.

(1) Two errors are "the same" when their texts differ only in changing parts (numbers, times, ids): these
stay one line per hour (k87, a host that is down). A RemoteError stays one line per `reason`, whatever ssh
says: unreachable, timeout and auth are its kinds. Where the line is drawn is the test writer's choice.

(2) The session is stopped or removed through the tools' own code while the judge (or the notification) is
running, so any way of noticing it (the spool, the state) can satisfy these tests. No ssh, no model, no wall
clock.
"""
import asyncio
import importlib

import pytest

import plugin_copy
import test_stop_drops_requests as stop_world

from claude_code_sessions import permissions, sessions, tools, watcher
from claude_code_sessions.remote import RemoteError
from claude_code_sessions.sessions import SessionError
from test_unreachable_log import Passes, down, passes  # noqa: F401
from test_watcher import (A_WORK, HOST, REMOTE, T_WORK, FakeHermes, events, machine, request,  # noqa: F401
                          track)

# --- (1) a second, different error of the same type -----------------------------------------------


def listing_failed(text):
    return SessionError("claude agents --json failed on %s: %s" % (HOST, text))


@pytest.mark.parametrize("first, second", [
    (listing_failed("claude: command not found"), listing_failed("Invalid API key, please run /login")),
    (ValueError("boom"), ValueError("the state file is not an object")),
], ids=["session_error", "unexpected"])
def test_a_different_error_of_the_same_type_is_logged_too(passes, first, second):
    passes.go(first, times=3)
    assert len(passes.lines()) == 1
    passes.go(second, times=3)
    records = passes.lines()
    assert len(records) == 1, "the second, different error was not logged: %r" % [r.getMessage() for r in records]


def test_two_errors_that_alternate_are_one_line_each(passes):
    for _ in range(4):
        passes.go(listing_failed("claude: command not found"))
        passes.go(listing_failed("Invalid API key, please run /login"))
    assert len(passes.lines()) == 2


CHANGING = {
    "elapsed": ["gave up after 14.2 s", "gave up after 9.87 s"],
    "count": ["3 of 12 sessions unreadable", "4 of 13 sessions unreadable"],
    "clock": ["2026-12-22T10:00:01Z: daemon not ready", "2026-12-22T10:01:07Z: daemon not ready"],
    "short_id": ["session 3f9a1c20 has no transcript", "session c07be455 has no transcript"],
    "uuid": ["no transcript for 6f0c1d2e-3a4b-4c5d-8e9f-0a1b2c3d4e5f",
             "no transcript for 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"],
    "temp_file": ["cannot write /tmp/tmp.481516", "cannot write /tmp/tmp.234299"],
}


@pytest.mark.parametrize("kind", sorted(CHANGING))
def test_errors_that_differ_only_in_changing_parts_stay_one_line(passes, kind):
    """Guard (green today): k87's hourly limit."""
    for text in CHANGING[kind] * 3:
        passes.go(listing_failed(text))
    assert len(passes.lines()) == 1


def test_a_down_host_whose_ssh_words_change_stays_one_line(passes):
    """Guard (green today): the kind of a RemoteError is its reason."""
    for detail in ("ssh: connect to host box1 port 22: Connection refused",
                   "ssh: connect to host box1 port 22: No route to host",
                   "kex_exchange_identification: Connection closed by remote host") * 3:
        passes.go(RemoteError(HOST, "unreachable", detail))
    assert len(passes.lines()) == 1


def test_errors_that_never_repeat_do_not_grow_the_memory_without_bound(passes):
    for n in range(watcher.MAX_SAID * 3):
        word = "".join(chr(ord("a") + int(digit)) for digit in str(n))   # digits alone would count as the same
        passes.go(SessionError("odd " + word), seconds=1)
    assert len(passes.watcher._said) <= watcher.MAX_SAID + 1
    assert len(passes.lines()) == watcher.MAX_SAID + 1   # beyond the bound: one line for the type
    passes.go(ValueError("new type"), seconds=1)
    assert len(passes.lines()) == 1
    passes.go(SessionError("later"), seconds=4000)
    assert len(passes.watcher._said) == 1 and len(passes.lines()) == 1


# --- (2) a doubt judged while its session is stopped or removed -----------------------------------

REGISTRY = """\
hosts:
  box1:
    commands: [claude]
"""


@pytest.fixture
def rig(machine, monkeypatch, tmp_path):
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(REGISTRY, encoding="utf-8")
    host = machine([[A_WORK, T_WORK]], requests=[request()])

    def drop(remote, session_id, short_id):
        with host.lock:
            host.requests = [r for r in host.requests if r.session_id != session_id]

    monkeypatch.setattr(sessions, "stop", lambda remote, id: None)
    monkeypatch.setattr(sessions, "remove", lambda remote, id: None)
    monkeypatch.setattr(permissions, "drop", drop)
    hermes = FakeHermes(answer="doubt: not covered by the task")
    track(hermes)
    deps = tools.Deps(hermes=hermes, registry_path=path, remote=lambda alias: REMOTE)
    one = watcher.Watcher(hermes, REMOTE, poll_s=5, sessions_s=60)

    def stop(short_id=A_WORK.id):
        out = tools.page_stop(deps, HOST, short_id)
        assert out["status"] == "ok", out

    def remove():
        args = {"host": HOST, "session": A_WORK.id}
        asked = tools._sessions_remove(args, deps)
        out = tools._sessions_remove(args, deps, approved=tools.confirm_gate.dialog_text(asked["description"]))
        assert out["status"] == "ok", out

    class Rig:
        pass

    r = Rig()
    r.hermes, r.stop, r.remove = hermes, stop, remove
    r.judge_pass = lambda: asyncio.run(one._requests())
    return r


def meanwhile(monkeypatch, hermes, method, action):
    """Run `action` while the watcher is inside `hermes.<method>`."""
    original, ran = getattr(hermes, method), []

    def inside(*args):
        out = original(*args)
        action()
        ran.append(True)
        return out

    monkeypatch.setattr(hermes, method, inside)
    return ran


@pytest.mark.parametrize("how", ["stop", "remove"])
def test_a_doubt_judged_after_its_session_went_away_reaches_nobody(rig, monkeypatch, how):
    ran = meanwhile(monkeypatch, rig.hermes, "ask_model", getattr(rig, how))
    rig.judge_pass()
    assert ran, "the judge did not run: the test proves nothing"
    assert events(rig.hermes, "doubt") == [], "a doubt of a session that is gone is in the inbox"
    assert rig.hermes.doubts == [] and rig.hermes.woken == [], "the conversation was told about it"


def test_a_stop_while_the_conversation_is_told_leaves_no_doubt_in_the_inbox(rig, monkeypatch):
    ran = meanwhile(monkeypatch, rig.hermes, "notify_doubt", rig.stop)
    rig.judge_pass()
    assert ran, "no notification: the test proves nothing"
    assert events(rig.hermes, "doubt") == []


def test_stopping_another_session_meanwhile_keeps_the_doubt(rig, monkeypatch):
    """Guard (green today)."""
    ran = meanwhile(monkeypatch, rig.hermes, "ask_model", lambda: rig.stop(T_WORK.id))
    rig.judge_pass()
    assert ran
    assert [e["request_id"] for e in events(rig.hermes, "doubt")] == ["req-1"]
    assert len(rig.hermes.doubts) == 1


def test_a_stop_through_another_module_copy_reaches_the_running_pass(rig, monkeypatch):
    plugin_copy.load("hccs_k146_copy")
    try:
        other = importlib.import_module("hccs_k146_copy.watcher")
        assert other is not watcher
        ran = meanwhile(monkeypatch, rig.hermes, "ask_model",
                        lambda: other.discard_doubts(rig.hermes.state, HOST, A_WORK.id))
        rig.judge_pass()
    finally:
        plugin_copy.evict("hccs_k146_copy")
    assert ran and events(rig.hermes, "doubt") == [] and rig.hermes.doubts == []


def test_a_discard_before_a_pass_does_not_silence_the_next_doubt(rig):
    """Guard: a resumed session asks again."""
    watcher.discard_doubts(rig.hermes.state, HOST, A_WORK.id)
    rig.judge_pass()
    assert len(events(rig.hermes, "doubt")) == 1


@pytest.fixture
def world(tmp_path, monkeypatch):
    return stop_world.World(tmp_path, monkeypatch)


@pytest.mark.parametrize("drop_fails", [False, True], ids=["drop_works", "drop_fails"])
def test_a_doubt_added_while_the_stop_cleans_up_is_discarded_too(world, monkeypatch, drop_fails):
    world.two_sessions_ask()
    real = permissions.drop

    def drop(*args):
        world.doubt("req-late", stop_world.A_WORK.id)
        if drop_fails:
            raise RuntimeError("the host hung up")
        return real(*args)

    monkeypatch.setattr(permissions, "drop", drop)
    assert world.stop()["status"] == "ok"
    assert world.doubts() == ["req-b"]

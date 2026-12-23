"""k63: when the watcher ends an adopted messenger whose target answered in plain text.

(a) A target that ends its turn with a question (blocked + idle, no waiting_for) after it was seen
working has finished its turn. (b) A turn so short that no listing showed it working ends the
messenger too, but only once the send is confirmed: the messenger needs 10 to 20 s to send, and
until then an idle target has not seen the message. (c) A session stopped or removed through the
plugin wakes nobody with "sent, no reply"; one that vanished on its own is still reported (k58).

The test writer's choices (the worker takes these names):
- the handle tells whether its send is confirmed as `DeliveryHandle.sent`: True once confirmed,
  anything false before. It is read on the handle, not on the host. A handle without it counts as
  not confirmed (the FakeHandle of test_watcher has none).
- "a few listings" (b): not at the first listing that shows it finished, and within 8 listings.
- a delivery ended this way is reported like a target that went idle: one `no_reply`.

The watcher runs as in test_watcher (fake host, intervals of hundredths of a second); stop and
remove go through the tools' own code. No ssh, no model, no Claude session.
"""
import gc
import importlib
import json
import subprocess
import sys
import tempfile
import time
from dataclasses import replace

import pytest

import plugin_copy
from claude_code_sessions import confirm_gate, messenger, permissions, remote, sessions, tools, transcript, watcher
from test_watcher import (BLOCKED, HOST, ORIGIN, PONG, REMOTE, SENT_NO_REPLY, T_DONE, T_WORK, FakeHandle,
                          FakeHermes, adopt, events, machine, run_watcher, shaped, track)  # noqa: F401

T = T_WORK.id
T_ASKS = replace(T_WORK, state="blocked", status="idle", waiting_for=None)   # ended its turn with a question
T_PROMPT = shaped(T_WORK, BLOCKED)   # blocked at a permission prompt: in the middle of its turn


class Handle(FakeHandle):
    """A messenger handle with `sent`: False for the first `confirm_after` waits, then True. `machine`
    (when given) lets it note how many listings had been made when it was confirmed and closed."""

    def __init__(self, waits, *, confirm_after=0, host=None, found=SENT_NO_REPLY):
        super().__init__(waits)
        self.confirm_after = confirm_after
        self.host = host
        self.found = found
        self.listed_when_closed = None

    @property
    def sent(self):
        return self.confirm_after is not None and self.wait_calls >= self.confirm_after

    def close(self):
        self.closed += 1
        if self.host is not None:
            self.listed_when_closed = self.host.list_calls
        return self.found


@pytest.fixture(autouse=True)
def no_other_remote_call(monkeypatch):
    """Ending a messenger costs no call of its own: whatever goes past the faked listing is recorded."""
    calls = []

    def trap(*args, **kwargs):
        calls.append(args)
        raise AssertionError("a remote call")

    for module, name in ((remote, "run"), (remote, "spawn"), (transcript, "read_result"),
                         (sessions, "read_logs")):
        monkeypatch.setattr(module, name, trap)
    yield calls
    assert calls == [], "the watcher made another call to the host: %r" % calls


def watch(hermes):
    run_watcher(hermes, sessions_s=10)   # beyond the test's timeout: only an open messenger lists again


def assert_only_listings(host, handle):
    """At most one listing a pass (one `wait` of the handle), and nothing else asked."""
    assert host.list_calls <= handle.wait_calls + 1, (host.list_calls, handle.wait_calls)
    assert host.pending_calls == 0 and host.logs_calls == [], host.calls


def assert_one_no_reply(hermes):
    found = events(hermes)
    assert [(e["kind"], e["session"]) for e in found] == [("no_reply", T)], found


# --- (a) asks after having worked ---------------------------------------------------------------


@pytest.mark.parametrize("confirm_after", [0, None], ids=["confirmed", "sent_unknown"])
def test_a_target_that_asks_after_working_ends_the_messenger(machine, confirm_after):
    hermes = FakeHermes(wake_ok=False)
    host = machine([[T_WORK], [T_WORK], [T_ASKS]])
    handle = Handle([None], confirm_after=confirm_after)   # would linger to messenger_timeout_s
    adopt(hermes, handle)
    watch(hermes)
    assert handle.closed == 1
    assert_one_no_reply(hermes)
    assert_only_listings(host, handle)


def test_a_target_at_a_permission_prompt_keeps_the_messenger(machine):
    """Guard: blocked with a waiting_for is the middle of a turn."""
    hermes = FakeHermes(wake_ok=False)
    machine([[T_WORK], [T_PROMPT]])
    handle = Handle([None] * 12 + [PONG])
    adopt(hermes, handle)
    watch(hermes)
    assert handle.closed == 0
    assert [e["kind"] for e in events(hermes)] == ["reply"]


# --- (b) a turn no listing showed ----------------------------------------------------------------


@pytest.mark.parametrize("finished", [T_DONE, T_ASKS], ids=["done", "asks"])
def test_a_turn_too_short_to_be_seen_ends_the_messenger_once_the_send_is_confirmed(machine, finished):
    hermes = FakeHermes(wake_ok=False)
    host = machine([[finished]])
    handle = Handle([None], confirm_after=4, host=host)
    adopt(hermes, handle)
    watch(hermes)
    assert handle.closed == 1
    assert handle.wait_calls >= 4, "closed before the send was confirmed"
    # the listings before the confirmation (up to 4 here) say nothing about the message
    assert handle.listed_when_closed <= 4 + 8, handle.listed_when_closed
    assert_one_no_reply(hermes)
    assert_only_listings(host, handle)


@pytest.mark.parametrize("seen", [T_DONE, T_ASKS], ids=["done", "asks"])
def test_without_a_confirmed_send_an_idle_target_keeps_the_messenger(machine, seen):
    """Guard: the messenger is still sending."""
    hermes = FakeHermes(wake_ok=False)
    machine([[seen]])
    handle = Handle([None] * 20 + [PONG], confirm_after=None)
    adopt(hermes, handle)
    watch(hermes)
    assert handle.closed == 0
    assert [e["kind"] for e in events(hermes)] == ["reply"]


@pytest.mark.parametrize("before", [T_DONE, T_ASKS], ids=["done", "asks"])
def test_one_finished_listing_right_after_the_confirmation_does_not_end_the_messenger(machine, before):
    """Guard: the target picks the message up a moment later (it was idle, or it asked and this is the
    answer), works and replies."""
    hermes = FakeHermes(wake_ok=False)
    machine([[before], [T_WORK]])
    handle = Handle([None] * 12 + [PONG])
    adopt(hermes, handle)
    watch(hermes)
    assert handle.closed == 0
    assert [e["kind"] for e in events(hermes)] == ["reply"]


def test_a_reply_found_when_the_short_turn_closes_the_messenger_is_delivered(machine):
    hermes = FakeHermes(wake_ok=False)
    host = machine([[T_DONE]])
    handle = Handle([None], host=host, found=PONG)
    adopt(hermes, handle)
    watch(hermes)
    [event] = events(hermes)
    assert event["kind"] == "reply" and "PONG" in event["text"], event


def test_the_real_handle_says_when_its_send_is_confirmed():
    """`DeliveryHandle.sent` over a stand-in messenger that reports a successful SendMessage when told."""
    events_of_a_send = [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "SendMessage",
                                                       "input": {"to": "beta", "message": "Hallo"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                                  "content": json.dumps({"success": True})}]}},
    ]
    script = ("import sys\n"
              "sys.stdin.readline()\n"
              "sys.stdout.write(%r)\n"
              "sys.stdout.flush()\n"
              "sys.stdin.read()\n" % "".join(json.dumps(e) + "\n" for e in events_of_a_send))
    err = tempfile.TemporaryFile()   # as `remote.spawn` gives it: stderr is a binary file (k161)
    proc = subprocess.Popen([sys.executable, "-I", "-c", script], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=err, text=True)
    proc.stderr = err
    handle = messenger.DeliveryHandle(proc, messenger.StreamWatch("beta", "Hallo"), 30)
    try:
        assert not getattr(handle, "sent", False), "confirmed before the messenger did anything"
        proc.stdin.write("go\n")
        proc.stdin.flush()
        deadline = time.monotonic() + 5
        while getattr(handle, "sent", False) is not True and time.monotonic() < deadline:
            time.sleep(0.01)
        assert getattr(handle, "sent", None) is True, "the open handle does not say that the send is confirmed"
        assert handle.wait(0) is None, "the messenger is still waiting for the reply"
    finally:
        handle.close()


# --- (c) stopped or removed through the plugin ----------------------------------------------------


class Hermes(FakeHermes):
    """The watcher's fake as the tools use it too."""

    def current_session_key(self):
        return ORIGIN


@pytest.fixture
def plugin(tmp_path, machine, monkeypatch):
    """(hermes, deps, stop_or_remove): the tools' stop and remove over the watcher's state."""
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text("hosts:\n  box1:\n    search_roots: [\"~/dev\"]\n    commands: [claude]\n", encoding="utf-8")
    hermes = Hermes(wake_ok=False)
    deps = tools.Deps(hermes=hermes, registry_path=path, remote=lambda alias: REMOTE)
    listed = [T_WORK]
    monkeypatch.setattr(permissions, "drop", lambda *a, **k: None)

    def act(action, short_id=T, fails=False):
        def verb(remote_, id):
            if fails:
                raise sessions.SessionError("claude %s %s failed on %s" % (action, id, HOST))

        def call(**extra):
            args = {"action": action, "host": HOST, "session": short_id, **extra}
            return json.loads(tools.claude_sessions(args, deps, session_id="s1"))

        with monkeypatch.context() as patch:
            patch.setattr(sessions, "list_sessions", lambda remote_: list(listed))
            patch.setattr(sessions, "stop", verb)
            patch.setattr(sessions, "remove", verb)
            out = call()
            if out["status"] == "confirm_needed":
                confirm_gate.pre_tool_call(tool_name="claude_sessions", session_id="s1", tool_call_id="c1",
                                           args={"action": action, "host": HOST, "session": short_id,
                                                 "confirm": True})
                out = call(confirm=True)
        assert out["status"] == ("error" if fails else "ok"), out

    return hermes, deps, act


@pytest.mark.parametrize("action", ["stop", "remove"])
def test_a_session_stopped_or_removed_through_the_plugin_wakes_nobody(machine, plugin, action):
    hermes, _deps, act = plugin
    hermes.wake_ok = True
    track(hermes)
    handle = FakeHandle([None])
    adopt(hermes, handle)
    act(action)
    machine([[]])
    watch(hermes)
    assert handle.closed == 1, "the messenger stays open"
    assert hermes.woken == [] and events(hermes) == [], (hermes.woken, events(hermes))


def test_a_reply_found_while_closing_the_messenger_of_a_stopped_session_is_delivered(machine, plugin):
    """Guard."""
    hermes, _deps, act = plugin
    track(hermes)
    handle = Handle([None], found=PONG)
    adopt(hermes, handle)
    act("stop")
    machine([[]])
    watch(hermes)
    [event] = events(hermes, "reply")
    assert "PONG" in event["text"] and events(hermes) == [event], events(hermes)


def test_a_stop_through_another_module_copy_wakes_nobody(machine):
    """Hermes loads one copy per profile: the page's stop can come from another one than the watcher's."""
    plugin_copy.load("hccs_k63_copy")
    try:
        other = importlib.import_module("hccs_k63_copy.watcher")
        assert other is not watcher
        hermes = FakeHermes()
        machine([[]])
        handle = FakeHandle([None])
        adopt(hermes, handle)
        other.discard_doubts(hermes.state, HOST, T)
        other.discard_doubts(hermes.state, HOST, T)   # the stop discards a second time after its cleanup
        run_watcher(hermes)
        assert handle.closed == 1 and hermes.woken == [] and events(hermes) == [], (hermes.woken, events(hermes))
        gc.collect()
        assert len(watcher._targets) == 0, "the mark outlives its messenger"
    finally:
        plugin_copy.evict("hccs_k63_copy")


def test_a_target_with_a_request_in_the_spool_is_in_the_middle_of_its_turn():
    """A listing can show a permission prompt like a question: blocked and idle, no `waiting_for`."""
    one = watcher.Watcher(FakeHermes(), REMOTE, poll_s=1, sessions_s=1)
    assert one._ended_turn(T_ASKS)
    one._pending = {T_ASKS.session_id}
    assert not one._ended_turn(T_ASKS)


@pytest.mark.parametrize("stopped, fails", [("3f9a1c20", False), (T, True)],
                         ids=["another_session_stopped", "stop_failed"])
def test_a_session_that_vanished_on_its_own_is_still_reported(machine, plugin, stopped, fails):
    """Guard (k58)."""
    hermes, _deps, act = plugin
    track(hermes, session_id=stopped)
    adopt(hermes, FakeHandle([None]))
    act("stop", stopped, fails)
    machine([[]])
    watch(hermes)
    assert_one_no_reply(hermes)

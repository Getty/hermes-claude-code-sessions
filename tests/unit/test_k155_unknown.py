"""k155: a message whose fate is not known is `unknown`, not `not_sent`.

The local ssh can die after the remote messenger has the message. In the messenger tests the process
start_delivery starts is a small script standing where ssh stands, so its exit status (a signal, an
exit code) and what close() does to it are those of the local ssh: killed, ending early, ended by
close(). Refused ssh and a missing command go through tests/fake_ssh. The tools, page and watcher run
over the fakes of test_tools and test_watcher.
"""
import json
import os
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_sessions import messenger, remote, tools
from claude_code_sessions.messenger import Delivery, Reply
from fakes import FAKE_SSH_WORDS, posix_only, ssh_words, write_script
from test_messenger import (MESSAGE, PEER_REPLY, SEND_TOOL_RESULT, SEND_TOOL_USE, TARGET, TURN_END,
                            events)
from test_page_actions import PageLikeHermes, closing_yields
from test_tools import ASKED, S_A, env  # noqa: F401
from test_watcher import T_WORK, FakeHandle, FakeHermes, adopt, events as inbox, machine, run_watcher  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
INIT = {"type": "system", "subtype": "init"}

# Run in ssh's place it prints the start marker of its command line first. Reads the instruction,
# prints FAKE_STREAM, then ends as FAKE_END says.
FAKE_BOTE = """#!%(python)s
import os, re, signal, sys, time
marker = re.search(r"hccs-[0-9a-f]{32}", " ".join(sys.argv[1:]))
if marker and not os.environ.get("FAKE_NO_MARKER"):
    sys.stdout.write(marker.group(0) + "\\n")
    sys.stdout.flush()
sys.stdin.readline()
end = os.environ["FAKE_END"]
if end == "late255":  # a refused ssh: the output ends a little before the exit code is there
    sys.stderr.write("ssh: connect to host box1 port 22: Connection refused\\n")
    sys.stderr.flush()
    os.close(1)
    os.close(2)
    time.sleep(0.3)
    os._exit(255)
if end == "term255":  # as ssh may: exit 255 when it is terminated
    signal.signal(signal.SIGTERM, lambda *a: os._exit(255))
sys.stdout.write(open(os.environ["FAKE_STREAM"], encoding="utf-8").read())
sys.stdout.flush()
with open(os.environ["FAKE_READY"], "w") as fh:
    fh.write(str(os.getpid()))
if end == "kill":
    os.kill(os.getpid(), getattr(signal, "SIGKILL", 9))  # Windows: exit code 9
if end.startswith("exit:"):
    sys.exit(int(end[5:]))
if end in ("sleep", "term255"):  # does not end on EOF: close() has to terminate it
    time.sleep(30)
for _ in sys.stdin:
    pass
"""


@pytest.fixture
def bote(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    script = tmp_path / "bote"
    write_script(script, FAKE_BOTE % {"python": sys.executable})
    stream, ready = tmp_path / "stream.jsonl", tmp_path / "ready"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FAKE_STREAM", str(stream))
    monkeypatch.setenv("FAKE_READY", str(ready))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    monkeypatch.delenv("FAKE_NO_MARKER", raising=False)
    monkeypatch.setattr(messenger, "CLOSE_WAIT_S", 0.3)
    handles = []

    def start(end, evs, *, command=None, timeout_s=30, raw=None, through_ssh=False):
        stream.write_text(raw if raw is not None else "".join(json.dumps(e) + "\n" for e in evs), encoding="utf-8")
        monkeypatch.setenv("FAKE_END", end)
        ssh = FAKE_SSH_WORDS if through_ssh else ssh_words(script)
        handle = messenger.start_delivery(remote.Remote(host="box1", ssh=ssh), TARGET, MESSAGE,
                                          command=command or str(script), timeout_s=timeout_s)
        handles.append(handle)
        return handle

    start.ready = ready
    yield start
    for handle in handles:
        handle.close()
    if ready.exists():
        try:
            os.kill(int(ready.read_text()), 9)
        except (OSError, ValueError):
            pass


def done(handle):
    delivery = handle.wait(15)
    assert delivery is not None, "the handle did not close"
    return delivery


def wait_ready(start):
    deadline = time.monotonic() + 10
    while not start.ready.exists():
        assert time.monotonic() < deadline, "the fake messenger did not start"
        time.sleep(0.02)
    time.sleep(0.2)  # let the reader thread take what was printed


def assert_unknown(delivery):
    assert delivery.sent is False, delivery
    assert delivery.unknown is True, delivery
    assert delivery.error and TARGET in delivery.error, "no cause: %r" % (delivery,)


def send_tool_use():
    return [INIT, events()[SEND_TOOL_USE]]


# ---- the messenger: unknown ----------------------------------------------------------------------


@pytest.mark.parametrize("end", ["kill", "exit:0", "exit:255", "exit:1"])
@pytest.mark.parametrize("stream", ["init", "tool_use"])
def test_output_that_ends_before_the_turn_is_unknown(bote, end, stream):
    delivery = done(bote(end, [INIT] if stream == "init" else send_tool_use()))
    assert_unknown(delivery)


@posix_only("no signals: a killed process on Windows has an ordinary exit code, like one that ended itself")
def test_a_messenger_killed_before_its_first_event_is_unknown(bote):
    """Ended by a signal, not by itself with an exit code."""
    assert_unknown(done(bote("kill", [])))


@pytest.mark.parametrize("end", ["sleep", "term255"])
@pytest.mark.parametrize("evs", [[], [INIT]], ids=["no_event", "after_init"])
def test_close_that_has_to_terminate_is_unknown(bote, end, evs):
    """Also when the terminated process exits 255: it did not end by itself."""
    handle = bote(end, evs)
    wait_ready(bote)
    assert_unknown(handle.close())


@pytest.mark.parametrize("end", ["sleep", "term255"])
def test_a_timeout_that_has_to_terminate_is_unknown(bote, end):
    assert_unknown(done(bote(end, [INIT], timeout_s=1.5)))


def test_exit_255_after_the_start_marker_and_before_any_event_is_unknown(bote):
    """The connection stood (the remote side printed its marker), then dropped."""
    assert_unknown(done(bote("exit:255", [])))


def test_a_send_reported_as_failed_is_unknown_when_the_output_ends_before_the_turn(bote):
    failed = events()[SEND_TOOL_RESULT]
    failed["message"]["content"][0]["is_error"] = True
    assert_unknown(done(bote("exit:0", [*send_tool_use(), failed])))


# ---- the messenger: still not unknown ------------------------------------------------------------


def test_exit_255_without_the_start_marker_stays_not_sent(bote, monkeypatch):
    monkeypatch.setenv("FAKE_NO_MARKER", "1")
    delivery = done(bote("exit:255", []))
    assert (delivery.sent, delivery.unknown) == (False, False), delivery


@pytest.mark.parametrize("code", [1, 127])
def test_another_exit_code_after_the_start_marker_stays_not_sent(bote, code):
    delivery = done(bote("exit:%d" % code, []))
    assert (delivery.sent, delivery.unknown) == (False, False), delivery


def test_a_refusal_whose_exit_code_comes_after_the_end_of_output_stays_not_sent(bote, monkeypatch):
    monkeypatch.setenv("FAKE_NO_MARKER", "1")
    delivery = done(bote("late255", []))
    assert (delivery.sent, delivery.unknown) == (False, False), delivery
    assert "Connection refused" in delivery.error, delivery


@pytest.mark.parametrize("mode, cause", [("refused", "Connection refused"), ("auth", "Permission denied")])
def test_ssh_that_refuses_stays_not_sent(bote, monkeypatch, mode, cause):
    monkeypatch.setenv("FAKE_SSH_MODE", mode)
    delivery = done(bote("exit:0", [], through_ssh=True))
    assert (delivery.sent, delivery.unknown) == (False, False), delivery
    assert cause in delivery.error, delivery


def test_a_missing_command_stays_not_sent(bote):
    delivery = done(bote("exit:0", [], command="/nonexistent/claude", through_ssh=True))
    assert (delivery.sent, delivery.unknown) == (False, False), delivery
    assert "127" in delivery.error, delivery


def test_output_that_is_no_stream_json_does_not_count_as_an_event(bote):
    delivery = done(bote("exit:1", [], raw="usage: claude [options]\n"))
    assert (delivery.sent, delivery.unknown) == (False, False), delivery


def test_a_turn_that_ended_unsent_stays_not_sent(bote):
    delivery = done(bote("wait", [INIT, events()[TURN_END]]))
    assert (delivery.sent, delivery.unknown) == (False, False), delivery


@pytest.mark.parametrize("end", ["kill", "exit:255", "sleep"])
def test_a_confirmed_send_is_sent_however_the_messenger_ends(bote, end):
    evs = [INIT, events()[SEND_TOOL_USE], events()[SEND_TOOL_RESULT]]
    handle = bote(end, evs)
    wait_ready(bote)
    delivery = handle.close()
    assert (delivery.sent, delivery.unknown) == (True, False), delivery


def test_a_reply_without_a_confirmed_send_is_not_unknown(bote):
    delivery = done(bote("exit:0", [INIT, events()[PEER_REPLY]]))
    assert delivery.reply is not None
    assert (delivery.sent, delivery.unknown) == (False, False), delivery


def test_delivery_is_not_unknown_unless_said():
    assert Delivery(sent=False, reply=None, idle=False, error=None).unknown is False


# ---- the tool and the page -----------------------------------------------------------------------

CAUSE = "the messenger did not confirm sending to hermes-alpha-1a2b (exit 255): connection reset"
ASKING = dict(state="blocked", status="idle", waiting_for=None)


def unknown():
    return Delivery(sent=False, reply=None, idle=False, error=CAUSE, unknown=True)


def send(env):
    return env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)


def assert_unknown_answer(out):
    assert out["status"] == "unknown", out
    assert (out["host"], out["id"], out["name"]) == ("box1", S_A.id, S_A.name), out
    assert CAUSE in out["error"], out
    note = out["note"]
    assert re.search(r"(?i)may have arrived", note), note
    assert re.search(r"(?i)\b(do not|don't|never)\b[^.]*(again|resend)", note), "no warning against resending: %r" % note
    assert "result" in note, "does not say to read the result first: %r" % note


def test_send_answers_unknown_with_cause_and_warning(env):
    env.sessions["box1"] = [S_A]
    env.delivery = unknown()
    assert_unknown_answer(send(env))
    assert env.calls("watcher.adopt") == []


def test_unknown_sets_the_answered_marker_as_if_it_had_arrived(env):
    env.sessions["box1"] = [replace(S_A, **ASKING)]
    env.delivery = unknown()
    assert send(env)["status"] == "unknown"
    out = send(env)
    assert out["status"] == "rejected", "a second answer of Hermes' own went out: %s" % out
    assert len(env.calls("messenger.start_delivery")) == 1


def test_send_to_a_target_gone_meanwhile_answers_unknown(env, monkeypatch):
    from test_tools import _send_and_then

    out = _send_and_then(env, monkeypatch, [], closes_with=unknown())

    assert out["status"] == "unknown", out
    assert CAUSE in out["error"] and re.search(r"(?i)may have arrived", out["note"]), out


def test_the_page_send_answers_unknown(env, monkeypatch):
    env.sessions["box1"] = [S_A]
    env.delivery = None
    closing_yields(monkeypatch, unknown())
    page = env.tools.Deps(hermes=PageLikeHermes(env.hermes.state), registry_path=env.path, remote=env.deps.remote)

    out = tools.page_send(page, "box1", S_A.id, "Stand?")

    assert out["status"] == "unknown", out
    assert CAUSE in out["error"] and out["note"], out


# ---- the watcher ---------------------------------------------------------------------------------


@pytest.mark.parametrize("listing", [[T_WORK], []], ids=["timed_out", "target_gone"])
def test_the_watcher_reports_an_adopted_unknown_delivery_as_may_have_arrived(machine, listing):
    hermes = FakeHermes(wake_ok=False)
    delivery = unknown()
    handle = FakeHandle([None, delivery] if listing else [None])
    handle.close = lambda: delivery  # what closing a messenger of a gone target finds
    adopt(hermes, handle)
    machine([listing])
    run_watcher(hermes, sessions_s=0.03)

    [(_key, text)] = hermes.woken
    [event] = inbox(hermes)
    for shown in (text, event["text"]):
        head = shown.split("\n", 1)[0]
        assert re.search(r"(?i)may have arrived", head), head
        assert not re.search(r"(?i)\bfailed, no reply|\bnot sent\b|\bsent, no reply", head), head
        assert CAUSE in shown, "the cause is missing: %r" % shown


# ---- texts ---------------------------------------------------------------------------------------


def test_the_shipped_skill_names_unknown():
    skill = (REPO / "claude_code_sessions/skills/claude-code-sessions/SKILL.md").read_text(encoding="utf-8")
    assert "`unknown`" in skill, "the skill does not say what `unknown` means"


def test_the_module_text_lists_unknown():
    assert "`unknown`" in tools.__doc__

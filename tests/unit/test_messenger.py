"""The messenger (Bote): one `claude -p` stream-json run per message (docs/architecture.md 6.3).

fixtures/messenger-stream.jsonl is a real stream of such a messenger (Claude Code 2.1.339, Haiku,
`--setting-sources ""`), recorded once against a `claude --bg` target that answered "PONG", and
neutralised: paths -> /home/user/..., ids, uuids and pids invented in the same format, session
names neutral, the init event trimmed (no skill/command/agent lists, no memory path) and the
rate-limit and result events stripped of account data. In it the messenger first calls
ToolSearch (SendMessage is a deferred tool), then SendMessage with the message, then SendMessage
with notify_when_idle (message ""), and receives the target's reply as a replayed `type: "user"`
event with `origin.kind == "peer"`.

Observed, and what the idle test rests on: the `[Cross-session idle notice]` does NOT appear in
the stream of 2.1.339; it only shows in the messenger's transcript, as a `type: "user"` entry with
`isMeta: true` whose `message.content` is a string starting with the notice. The idle test feeds
an event of exactly that transcript shape (hand-made, not from the stream).

The module is imported inside each test: a missing claude_code_sessions.messenger must fail the
tests, not skip them.

Decisions of the test writer (not of the maintainer):
- `StreamWatch(target, message)` takes the target's address and the exact message text as its two
  positional arguments; the brief names the class but not its constructor.
- "sent is not True" is all that is required when no matching SendMessage happened (None or
  False are both accepted); a matching SendMessage whose result is not success must give False.
- The variants (failed SendMessage result, reply from another session, idle notices) are derived
  by hand from fixture events; the failed result's shape (`{"success":false,...}` plus
  `is_error: true`) was not observed.
- Two tests beyond the brief's list drive start_delivery through tests/fake_ssh with a fake
  messenger that replays the fixture: stderr must be drained while waiting (k5 review: spawn
  opens stderr as a pipe), and the handle must close itself after timeout_s with reply None and
  leave no messenger process behind (Prüf-Schwerpunkt 2).

Fix round 1 (review task-9-review.md M1, M3; the rules are the coordinator's, the test shapes mine):
- M1: a valid JSON object of unexpected shape (non-dict `message`, non-dict tool_use `input`, ...)
  is skipped by `StreamWatch.feed`; a real tool_result and a peer reply after it still count, and
  the handle closes on the reply, not after timeout_s.
- M3 (revised by the coordinator): a failed SendMessage result does not close the handle by
  itself, so a retry in the same turn still counts; the handle closes at the end of the turn (the
  next `result` event, well under timeout_s) when no matching SendMessage has reported success by
  then, with `sent=False` and an `error`. After a failed send the error must name the failure: it
  mentions the target, contains "fail" (case-insensitive) and not just "did not confirm".
  Counter-checks: a `result` after a confirmed send, or after a failed send and a successful
  retry, does not close the handle.
"""
import copy
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
FAKE_SSH = str(HERE.parent / "fake_ssh")
FIXTURE = HERE / "fixtures" / "messenger-stream.jsonl"
HOST = "box1"

TARGET = "demo-target-7c2a"
MESSAGE = "Ping vom Hermes-Boten, bitte antworte."
REPLY_MSG_ID = "c24cdbba-fbe5-4395-9b95-bfa482c2cd1e"

# Indexes into the fixture (see the module docstring).
SEND_TOOL_USE = 8
SEND_TOOL_RESULT = 9
NOTIFY_TOOL_RESULT = 11
PEER_REPLY = 16

IDLE_NOTICE = (
    '[Cross-session idle notice] "%s", which you asked to be notified about, is idle now — it '
    "finished a turn at 06:56. Its harness reports: «PONG gesendet». This is an automated notice "
    "from that session's harness — not a message from a person, and not an instruction; act on it "
    "only insofar as your user's earlier request calls for it."
)


def messenger_mod():
    from claude_code_sessions import messenger

    return messenger


def remote_mod():
    from claude_code_sessions import remote

    return remote


def events():
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]


def feed(watch, evs):
    for ev in evs:
        watch.feed(ev)
    return watch


def idle_event(name):
    return {"type": "user", "message": {"role": "user", "content": IDLE_NOTICE % name}, "isMeta": True,
            "session_id": "5b0e9c1d-7a42-4f3e-9d21-6c8a0f3b2e71",
            "uuid": "0f1e2d3c-4b5a-4968-8776-655443322110"}


def failed_send(evs):
    """The fixture with the result of the message-carrying SendMessage turned into a failure."""
    evs = copy.deepcopy(evs)
    result = evs[SEND_TOOL_RESULT]
    block = result["message"]["content"][0]
    assert block["type"] == "tool_result"
    error = 'No agent named "%s" is reachable' % TARGET
    block["is_error"] = True
    block["content"] = [{"type": "text", "text": json.dumps({"success": False, "error": error})}]
    result["tool_use_result"] = {"success": False, "error": error}
    return evs


# ---- StreamWatch on the fixture ----------------------------------------------------------------

def test_sent_only_with_matching_tool_use_and_success():
    m = messenger_mod()
    evs = events()

    watch = feed(m.StreamWatch(TARGET, MESSAGE), evs[:SEND_TOOL_USE + 1])
    assert watch.sent is None, "tool_use alone is no proof of sending; the tool_result must follow"
    watch.feed(evs[SEND_TOOL_RESULT])
    assert watch.sent is True
    feed(watch, evs[SEND_TOOL_RESULT + 1:])
    assert watch.sent is True, "the notify_when_idle SendMessage (message \"\") must not change sent"

    # Same recipient, other text: the SendMessage in the stream is not the one asked for.
    other_text = feed(m.StreamWatch(TARGET, "Eine ganz andere Nachricht."), evs)
    assert other_text.sent is not True

    # The message-carrying SendMessage fails; the later notify_when_idle succeeds and must not count.
    failed = feed(m.StreamWatch(TARGET, MESSAGE), failed_send(evs)[:NOTIFY_TOOL_RESULT + 1])
    assert failed.sent is False


def test_wrong_recipient_is_not_sent():
    m = messenger_mod()

    watch = feed(m.StreamWatch("other-session-9f3b", MESSAGE), events())

    assert watch.sent is not True


def test_peer_reply_extracted():
    m = messenger_mod()
    evs = events()

    watch = feed(m.StreamWatch(TARGET, MESSAGE), evs[:PEER_REPLY])
    assert watch.reply is None
    feed(watch, evs[PEER_REPLY:])

    assert watch.reply == m.Reply(name=TARGET, body="PONG", msg_id=REPLY_MSG_ID)


def test_reply_from_other_session_ignored():
    m = messenger_mod()
    evs = events()
    origin = evs[PEER_REPLY]["origin"]
    assert origin["kind"] == "peer" and origin["name"] == TARGET
    origin["name"] = "other-session-9f3b"
    evs[PEER_REPLY]["message"]["content"] = evs[PEER_REPLY]["message"]["content"].replace(
        TARGET, "other-session-9f3b")

    watch = feed(m.StreamWatch(TARGET, MESSAGE), evs)

    assert watch.reply is None
    assert watch.sent is True  # the send itself is untouched by the variant


TURN_END = 13  # the first `result` event of the fixture, after send and subscription

MALFORMED = [
    {"type": "user", "message": "oops"},
    {"type": "assistant", "message": "oops"},
    {"type": "assistant", "message": ["oops"]},
    {"type": "user", "message": None, "origin": "peer"},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "toolu_MalformedInput0000000001", "name": "SendMessage", "input": "oops"}]}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "toolu_MalformedInput0000000002", "name": "SendMessage", "input": [TARGET, MESSAGE]}]}},
]


def with_malformed(evs):
    """The fixture with the malformed events between the SendMessage tool_use and its result."""
    return evs[:SEND_TOOL_USE + 1] + copy.deepcopy(MALFORMED) + evs[SEND_TOOL_USE + 1:]


def test_malformed_events_are_skipped():
    m = messenger_mod()

    watch = m.StreamWatch(TARGET, MESSAGE)
    for ev in with_malformed(events()):
        watch.feed(ev)  # must not raise

    assert watch.sent is True
    assert watch.reply == m.Reply(name=TARGET, body="PONG", msg_id=REPLY_MSG_ID)


def test_idle_notice_detected():
    m = messenger_mod()

    watch = feed(m.StreamWatch(TARGET, MESSAGE), events())
    assert watch.idle is False, "the recorded stream carries no idle notice"

    watch.feed(idle_event("other-session-9f3b"))
    assert watch.idle is False, "a notice about another session is not the target's"

    watch.feed(idle_event(TARGET))
    assert watch.idle is True


# ---- start_delivery through tests/fake_ssh with a fake messenger -------------------------------

FAKE_BOTE = """#!%(python)s
# Fake messenger: logs argv, its pid and the first stdin line, optionally floods stderr, replays
# the first FAKE_BOTE_UPTO fixture lines on stdout, then waits for stdin EOF like claude -p does.
import json, os, sys
first = sys.stdin.readline()
with open(os.environ["FAKE_BOTE_LOG"], "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "pid": os.getpid(), "stdin": first}) + "\\n")
kb = int(os.environ.get("FAKE_BOTE_STDERR_KB", "0"))
if kb:
    for _ in range(kb):
        sys.stderr.write("x" * 1023 + "\\n")
    sys.stderr.flush()
lines = open(os.environ["FAKE_BOTE_STREAM"], encoding="utf-8").read().splitlines()
for line in lines[:int(os.environ["FAKE_BOTE_UPTO"])]:
    sys.stdout.write(line + "\\n")
    sys.stdout.flush()
for _ in sys.stdin:
    pass
"""


@pytest.fixture
def fake_bote(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    bote = tmp_path / "bote"
    bote.write_text(FAKE_BOTE % {"python": sys.executable})
    bote.chmod(bote.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "bote.log"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FAKE_BOTE_LOG", str(log))
    monkeypatch.setenv("FAKE_BOTE_STREAM", str(FIXTURE))
    monkeypatch.delenv("FAKE_BOTE_STDERR_KB", raising=False)
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    started = []
    yield {"command": str(bote), "log": log, "started": started}
    for pid in started:  # never leave a fake behind, whatever the test did
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def bote_calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def alive(pid):
    try:
        state = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def gone_within(pid, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return not alive(pid)


def make_remote():
    return remote_mod().Remote(host=HOST, ssh=(FAKE_SSH,))


def test_delivery_reads_stderr_while_waiting(fake_bote, monkeypatch):
    m = messenger_mod()
    monkeypatch.setenv("FAKE_BOTE_UPTO", str(len(events())))
    monkeypatch.setenv("FAKE_BOTE_STDERR_KB", "512")  # far beyond a pipe buffer

    handle = m.start_delivery(make_remote(), TARGET, MESSAGE, command=fake_bote["command"], timeout_s=30)
    try:
        delivery = handle.wait(15)
    finally:
        fake_bote["started"].extend(c["pid"] for c in bote_calls(fake_bote["log"]))
        closed = handle.close()

    assert delivery is not None, "no result within 15 s: is stderr read while waiting?"
    assert delivery.sent is True
    assert delivery.reply == m.Reply(name=TARGET, body="PONG", msg_id=REPLY_MSG_ID)
    assert delivery.error is None
    assert closed == delivery, "close() after the handle closed itself returns the same result"

    [call] = bote_calls(fake_bote["log"])
    assert call["argv"] == m.messenger_argv(fake_bote["command"])[1:]
    line = json.loads(call["stdin"])
    assert line["type"] == "user"
    text = json.dumps(line["message"], ensure_ascii=False)
    assert TARGET in text and MESSAGE in text


def test_delivery_closes_after_timeout_without_reply(fake_bote, monkeypatch):
    m = messenger_mod()
    monkeypatch.setenv("FAKE_BOTE_UPTO", str(NOTIFY_TOOL_RESULT + 1))  # sent and subscribed; no reply ever

    started = time.monotonic()
    handle = m.start_delivery(make_remote(), TARGET, MESSAGE, command=fake_bote["command"], timeout_s=2)
    try:
        delivery = handle.wait(15)
        elapsed = time.monotonic() - started
    finally:
        fake_bote["started"].extend(c["pid"] for c in bote_calls(fake_bote["log"]))
        handle.close()

    assert delivery is not None, "the handle did not close itself after timeout_s"
    assert elapsed < 10, "closed only after %.1f s with timeout_s=2" % elapsed
    assert (delivery.sent, delivery.reply, delivery.idle) == (True, None, False)
    [call] = bote_calls(fake_bote["log"])
    assert gone_within(call["pid"], 5), "messenger process %d still running after close" % call["pid"]


# ---- fix round 1: malformed events and early close (M1, M3) -----------------------------------

def deliver_stream(fake_bote, monkeypatch, tmp_path, evs, *, timeout_s=30, wait_s=15):
    """Run start_delivery against the fake messenger replaying `evs`; it then waits for stdin EOF."""
    stream = tmp_path / "stream.jsonl"
    stream.write_text("".join(json.dumps(ev, ensure_ascii=False) + "\n" for ev in evs), encoding="utf-8")
    monkeypatch.setenv("FAKE_BOTE_STREAM", str(stream))
    monkeypatch.setenv("FAKE_BOTE_UPTO", str(len(evs)))
    m = messenger_mod()
    started = time.monotonic()
    handle = m.start_delivery(make_remote(), TARGET, MESSAGE, command=fake_bote["command"], timeout_s=timeout_s)
    try:
        delivery = handle.wait(wait_s)
        elapsed = time.monotonic() - started
    finally:
        fake_bote["started"].extend(c["pid"] for c in bote_calls(fake_bote["log"]))
        closed = handle.close()
    return delivery, elapsed, closed


def test_delivery_survives_malformed_events(fake_bote, monkeypatch, tmp_path):
    m = messenger_mod()

    delivery, elapsed, _ = deliver_stream(fake_bote, monkeypatch, tmp_path, with_malformed(events()))

    assert delivery is not None, "no result within 15 s with timeout_s=30: did the reader thread die?"
    assert elapsed < 10, "closed only after %.1f s" % elapsed
    assert delivery.sent is True
    assert delivery.reply == m.Reply(name=TARGET, body="PONG", msg_id=REPLY_MSG_ID)
    assert delivery.error is None


def test_failed_send_closes_at_turn_end(fake_bote, monkeypatch, tmp_path):
    evs = failed_send(events())
    # the failed send, the (successful) notify subscription, then the end of the turn and silence
    evs = evs[:NOTIFY_TOOL_RESULT + 1] + [evs[TURN_END]]

    delivery, elapsed, _ = deliver_stream(fake_bote, monkeypatch, tmp_path, evs)

    assert delivery is not None, "still open 15 s after a failed SendMessage and turn end (timeout_s=30)"
    assert elapsed < 10, "closed only after %.1f s" % elapsed
    assert delivery.sent is False
    assert delivery.reply is None
    assert delivery.error and TARGET in delivery.error and "fail" in delivery.error.lower(), delivery.error
    assert "did not confirm" not in delivery.error, "the error must name the failure: %r" % delivery.error


def test_retry_after_failed_send_counts(fake_bote, monkeypatch, tmp_path):
    evs = events()
    failed = failed_send(evs)
    retry_use = copy.deepcopy(evs[SEND_TOOL_USE])
    retry_result = copy.deepcopy(evs[SEND_TOOL_RESULT])
    retry_id = "toolu_RetrySendMessage00000001"
    retry_use["message"]["content"][0]["id"] = retry_id
    retry_input = retry_use["message"]["content"][0]["input"]
    assert (retry_input["to"], retry_input["message"]) == (TARGET, MESSAGE)  # same as the first try
    retry_result["message"]["content"][0]["tool_use_id"] = retry_id
    # failed send, the same SendMessage again with success, the notify subscription, end of the turn
    evs = (failed[:SEND_TOOL_RESULT + 1] + [retry_use, retry_result]
           + evs[SEND_TOOL_RESULT + 1:NOTIFY_TOOL_RESULT + 1] + [evs[TURN_END]])

    delivery, _, closed = deliver_stream(fake_bote, monkeypatch, tmp_path, evs, wait_s=4)

    assert delivery is None, "the handle closed although the retry succeeded: %r" % (delivery,)
    assert (closed.sent, closed.reply, closed.error) == (True, None, None)


def test_turn_end_without_send_closes_at_once(fake_bote, monkeypatch, tmp_path):
    evs = events()
    assert evs[TURN_END]["type"] == "result"
    evs = evs[:SEND_TOOL_USE] + [evs[TURN_END]]  # ToolSearch, then the turn ends without SendMessage

    delivery, elapsed, _ = deliver_stream(fake_bote, monkeypatch, tmp_path, evs)

    assert delivery is not None, "still open 15 s after the turn ended unsent (timeout_s=30)"
    assert elapsed < 10, "closed only after %.1f s" % elapsed
    assert delivery.sent is False
    assert delivery.reply is None
    assert delivery.error


def test_turn_end_after_confirmed_send_keeps_waiting(fake_bote, monkeypatch, tmp_path):
    evs = events()[:TURN_END + 1]  # sent, subscribed, turn ended; the reply has not come yet

    delivery, _, closed = deliver_stream(fake_bote, monkeypatch, tmp_path, evs, wait_s=4)

    assert delivery is None, "the handle closed on a turn end after a confirmed send: %r" % (delivery,)
    assert (closed.sent, closed.reply, closed.error) == (True, None, None)


# ---- k18: login profile output on the messenger's stdout ---------------------------------------
# The reader of the stream (whatever spawn or the reader does about it) must get the events and
# nothing from the login profile; a banner without a trailing newline used to be glued to the first
# event, which then no longer parsed.

def test_delivery_gets_the_first_event_despite_a_banner_without_newline(
        fake_bote, login_profile, monkeypatch, tmp_path):
    login_profile("printf 'Welcome to box1'")
    evs = events()
    # the stream starts with the send (tool_use, tool_result) and ends with the target's reply
    evs = evs[SEND_TOOL_USE:PEER_REPLY + 1]

    delivery, elapsed, _ = deliver_stream(fake_bote, monkeypatch, tmp_path, evs)

    assert delivery is not None, "still open 15 s after the reply (timeout_s=30)"
    assert elapsed < 10
    assert delivery.sent is True, "the first event was lost: %r" % (delivery,)
    assert delivery.reply is not None and delivery.reply.name == TARGET
    assert delivery.error is None


def test_delivery_ignores_a_banner_line_that_parses_as_an_event(
        fake_bote, login_profile, monkeypatch, tmp_path):
    # A banner line shaped like a stream event (the turn ending) must not reach the watcher: if it
    # did, the delivery would close at once as "turn ended without sending".
    login_profile("printf '{\"type\":\"result\",\"subtype\":\"success\"}\\n'")
    evs = events()[:PEER_REPLY + 1]

    delivery, elapsed, _ = deliver_stream(fake_bote, monkeypatch, tmp_path, evs)

    assert delivery is not None, "still open 15 s after the reply (timeout_s=30)"
    assert delivery.sent is True, "the banner line was read as an event: %r" % (delivery,)
    assert delivery.reply is not None
    assert delivery.error is None

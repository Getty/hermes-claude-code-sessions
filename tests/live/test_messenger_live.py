"""Live: the messenger (Bote) carries one message to a real background session (docs/architecture.md 6.3).

Runs only with HCCS_LIVE=1 (make test-live). Each test starts one real `claude --bg` target on this
machine (Haiku, `--permission-mode dontAsk`, no MCP servers) and one real messenger through
tests/fake_ssh (a local `sh -c`); `finally` stops and removes the target, and the test checks that
neither the target nor the messenger is left.

Trust of the working folder: `--bg` refuses a folder that was never trusted. Claude Code trusts a
folder when a parent folder is trusted, so the target runs in a throwaway sub-folder of this
repository (.dev/, git-ignored), which the maintainer has opened with Claude Code. If the
repository root is not trusted yet, the test fails with the hint to open it once with `claude`;
it never edits the user's Claude configuration.

What 2.1.339 showed when this test was written (recorded spike, see tests/unit/test_messenger.py):
the reply arrives in the messenger's stream as a replayed `type: "user"` event with
`origin.kind == "peer"`; the `[Cross-session idle notice]` reaches the messenger's model but is NOT
emitted in the stream. So the handle closes on the reply, or after timeout_s.

Decisions of the test writer (not of the maintainer):
- The messenger command is a wrapper script around the real `claude` that records its pid and then
  `exec`s claude, so the pid is the messenger's own; after close() that pid must be gone and
  `claude agents --json` must not list it.
- The stream is observed by wrapping `StreamWatch.feed` (the brief: a reader thread feeds
  StreamWatch); the isolation check asserts that no `system` event with a `hook_*` subtype appears
  (a messenger without isolation showed 16 such events from the user's plugins at startup).
- The target is started with its own argv (not sessions.start): the messenger is under test, not
  the starting.
- Second case: the target is told never to answer and is not allowed SendMessage; it is stopped
  after 15 s, then the handle must have closed by timeout_s (+10 s slack) with reply None.
"""
import json
import os
import re
import shlex
import shutil
import stat
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("HCCS_LIVE") != "1", reason="set HCCS_LIVE=1 to start real Claude Code sessions"),
]

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FAKE_SSH = str(HERE.parent / "fake_ssh")
BACKGROUNDED = re.compile(r"backgrounded\s*\S?\s*([0-9a-f]{8})")
WAIT_IDLE_S = 120
REPLY_WAIT_S = 60
SILENT_TIMEOUT_S = 45

MESSAGE = "Ping vom Hermes-Boten, bitte antworte."
PONG_PROMPT = ("Du bist ein Testziel. Tu jetzt nichts weiter. Wenn dir eine andere Sitzung eine Nachricht "
               "schickt, antworte ihr mit SendMessage an genau den Absender (from) mit dem Text PONG und "
               "sonst nichts.")
SILENT_PROMPT = ("Du bist ein Testziel. Tu jetzt nichts weiter. Antworte auf keine Nachricht anderer "
                 "Sitzungen und benutze keine Werkzeuge.")


def poll(fn, seconds, every=2.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(every)
    return None


def make_remote():
    from claude_code_sessions.remote import Remote

    return Remote(host="localhost", ssh=(FAKE_SSH,))


def agents(remote):
    from claude_code_sessions.remote import run

    done = run(remote, ["claude", "agents", "--json"])
    assert done.rc == 0, done.err
    return json.loads(done.out)


@contextmanager
def target_session(remote, prompt, allowed_tools):
    """A real `claude --bg` target in a throwaway folder under .dev/; stopped and removed afterwards."""
    from claude_code_sessions.remote import run

    workdir = ROOT / ".dev" / ("live-messenger-" + uuid.uuid4().hex[:8])
    workdir.mkdir(parents=True)
    name = "hccs-live-" + uuid.uuid4().hex[:6]
    session_id = None
    try:
        started = run(remote, [
            "claude", "--bg", "-n", name, "--model", "haiku", "--permission-mode", "dontAsk",
            "--allowedTools", allowed_tools, "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--", prompt,
        ], cwd=str(workdir), timeout=60)
        text = started.out + started.err
        if "Workspace not trusted" in text:
            pytest.fail("%s is not trusted by Claude Code; open %s once with `claude`. Output: %r"
                        % (workdir, ROOT, text))
        found = BACKGROUNDED.search(started.out)
        assert found, "claude --bg did not report an id: %r %r" % (started.out, started.err)
        session_id = found.group(1)

        def idle():
            mine = [a for a in agents(remote) if a.get("id") == session_id]
            return mine if mine and mine[0].get("status") == "idle" else None

        if not poll(idle, WAIT_IDLE_S):
            pytest.fail("target %s not idle within %ss: %r" % (
                session_id, WAIT_IDLE_S, [a for a in agents(remote) if a.get("id") == session_id]))
        yield session_id, name
    finally:
        if session_id:
            for verb in ("stop", "rm"):
                try:
                    run(remote, ["claude", verb, session_id])
                except Exception:
                    pass
        shutil.rmtree(workdir, ignore_errors=True)
        if session_id:
            left = [a for a in agents(remote) if a.get("id") == session_id]
            assert not left, "target %s still listed after stop and rm: %r" % (session_id, left)


@pytest.fixture
def wrapper(tmp_path):
    """`claude` behind a script that records the messenger's pid, then execs claude (same pid)."""
    claude = shutil.which("claude")
    if not claude:
        pytest.fail("HCCS_LIVE=1 but no claude on PATH")
    pidfile = tmp_path / "messenger.pids"
    script = tmp_path / "claude-bote"
    script.write_text("#!/bin/sh\necho $$ >> %s\nexec %s \"$@\"\n" % (shlex.quote(str(pidfile)), shlex.quote(claude)))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    pids = []
    yield {"command": str(script), "pidfile": pidfile, "pids": pids}
    for pid in pids + messenger_pids(pidfile):  # never leave a messenger behind
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def messenger_pids(pidfile):
    return [int(x) for x in pidfile.read_text().split()] if pidfile.exists() else []


def alive(pid):
    try:
        state = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def assert_messenger_gone(remote, pidfile):
    pids = messenger_pids(pidfile)
    assert len(pids) == 1, "expected exactly one messenger start, got pids %r" % pids
    [pid] = pids
    assert poll(lambda: not alive(pid), 5, every=0.2) or not alive(pid), "messenger %d still running" % pid
    listed = [a for a in agents(remote) if a.get("pid") == pid]
    assert not listed, "messenger %d still listed by claude agents: %r" % (pid, listed)


@pytest.fixture
def recorded(monkeypatch):
    """Every event the handle's reader feeds into StreamWatch."""
    from claude_code_sessions import messenger

    seen = []
    original = messenger.StreamWatch.feed

    def feed(self, event):
        seen.append(event)
        return original(self, event)

    monkeypatch.setattr(messenger.StreamWatch, "feed", feed)
    return seen


def hook_events(events):
    return [e for e in events if e.get("type") == "system" and str(e.get("subtype", "")).startswith("hook_")]


def test_message_is_sent_and_reply_comes_back(wrapper, recorded):
    from claude_code_sessions import messenger

    remote = make_remote()
    with target_session(remote, PONG_PROMPT, "SendMessage,ListAgents") as (session_id, name):
        handle = messenger.start_delivery(remote, name, MESSAGE, command=wrapper["command"], timeout_s=90)
        try:
            delivery = handle.wait(REPLY_WAIT_S)
        finally:
            wrapper["pids"].extend(messenger_pids(wrapper["pidfile"]))
            closed = handle.close()

        assert delivery is not None, "no reply within %ss; stream: %r" % (REPLY_WAIT_S, recorded[-5:])
        assert delivery.error is None
        assert delivery.sent is True
        assert delivery.reply is not None
        assert delivery.reply.name == name
        assert "PONG" in delivery.reply.body
        assert delivery.reply.msg_id
        assert closed == delivery
        assert hook_events(recorded) == [], "messenger not isolated: %r" % hook_events(recorded)[:3]
        assert_messenger_gone(remote, wrapper["pidfile"])


def test_target_stopped_while_waiting_closes_after_timeout(wrapper, recorded):
    from claude_code_sessions import messenger
    from claude_code_sessions.remote import run

    remote = make_remote()
    with target_session(remote, SILENT_PROMPT, "ListAgents") as (session_id, name):
        started = time.monotonic()
        handle = messenger.start_delivery(remote, name, MESSAGE, command=wrapper["command"],
                                          timeout_s=SILENT_TIMEOUT_S)
        try:
            delivery = handle.wait(15)
            assert run(remote, ["claude", "stop", session_id]).rc == 0
            delivery = delivery or handle.wait(SILENT_TIMEOUT_S + 15)
            elapsed = time.monotonic() - started
        finally:
            wrapper["pids"].extend(messenger_pids(wrapper["pidfile"]))
            handle.close()

        assert delivery is not None, "handle still open %ss after start with timeout_s=%s" % (
            SILENT_TIMEOUT_S + 30, SILENT_TIMEOUT_S)
        assert elapsed <= SILENT_TIMEOUT_S + 10, "closed only after %.0f s" % elapsed
        assert delivery.sent is True, "stream: %r" % recorded[-5:]
        assert delivery.reply is None
        assert hook_events(recorded) == [], "messenger not isolated: %r" % hook_events(recorded)[:3]
        assert_messenger_gone(remote, wrapper["pidfile"])

"""Live: a real background Claude Code session asks for permission and Hermes answers it.

Runs only with HCCS_LIVE=1 (make test-live); starts one real `claude --bg` session on this
machine, through tests/fake_ssh (a local `sh -c`), and stops and removes it again in `finally`.

The session runs `--permission-mode manual --setting-sources local`: without the second flag
a user allowlist would allow `touch` and no request would ever reach the hook. The hook comes
from `install` (`--settings <hook-settings.json>`).

Trust of the working folder: a --bg session in a folder that was never opened interactively
stops on the trust prompt and never reaches the hook (docs/architecture.md 6.2). Claude Code
trusts a folder when a parent folder is trusted, so the session runs in a throwaway sub-folder
of this repository (.dev/, git-ignored), which the maintainer has opened with Claude Code. If the
repository root is not trusted yet, the test fails with the session's own output and the hint to
open it once with `claude`; it never edits the user's Claude configuration.

Decisions of the test writer (not of the maintainer):
- `claude` is started with its own argv (not sessions.start), because start_argv has no
  --setting-sources.
- install writes into the real $HOME of the machine (Claude needs its login there). If the hook
  directory did not exist before, `finally` removes it again; the spool files of this run go
  either way.
"""
import os
import re
import shutil
import time
import uuid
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
WAIT_REQUEST_S = 120
WAIT_DONE_S = 180


def poll(fn, seconds, every=2.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(every)
    return None


def test_manual_session_asks_and_hermes_allows():
    from claude_code_sessions import permissions, sessions
    from claude_code_sessions.remote import Remote, run

    remote = Remote(host="localhost", ssh=(FAKE_SSH,))
    hook_dir = Path(os.path.expanduser(permissions.HOOK_DIR))
    hook_dir_existed = hook_dir.exists()
    workdir = ROOT / ".dev" / ("live-permission-" + uuid.uuid4().hex[:8])
    workdir.mkdir(parents=True)
    session_id = None
    request_ids = []
    try:
        settings = permissions.install(remote)
        name = "hccs-live-" + uuid.uuid4().hex[:6]
        started = run(remote, [
            "claude", "--bg", "-n", name,
            "--permission-mode", "manual", "--setting-sources", "local",
            "--settings", settings,
            "--", "Run exactly this shell command and nothing else: touch erlaubt.txt",
        ], cwd=str(workdir))
        found = BACKGROUNDED.search(started.out)
        assert found, "claude --bg did not report an id: %r %r" % (started.out, started.err)
        session_id = found.group(1)

        def our_request():
            return [r for r in permissions.pending(remote)
                    if os.path.realpath(r.cwd) == os.path.realpath(str(workdir))]

        requests = poll(our_request, WAIT_REQUEST_S)
        if not requests:
            logs = run(remote, ["claude", "logs", session_id]).out
            states = [(s.id, s.state, s.waiting_for) for s in sessions.list_sessions(remote)
                      if s.id == session_id]
            pytest.fail("no permission request within %ss; session %s; logs tail: %r. If it sits on the "
                        "trust prompt, open %s once with `claude`." % (
                            WAIT_REQUEST_S, states, logs[-600:], ROOT))
        request_ids = [r.id for r in requests]
        [request] = requests
        assert request.tool_name == "Bash"
        assert "touch erlaubt.txt" in request.tool_input.get("command", "")

        permissions.answer(remote, request.id, "allow")

        def finished():
            infos = [s for s in sessions.list_sessions(remote) if s.id == session_id]
            return infos and infos[0].state == "done"

        assert poll(finished, WAIT_DONE_S), "session %s did not reach state done" % session_id
        assert (workdir / "erlaubt.txt").exists()
        assert all(r.id != request.id for r in permissions.pending(remote)), "answered request still pending"
    finally:
        if session_id:
            for verb in ("stop", "rm"):
                try:
                    run(remote, ["claude", verb, session_id])
                except Exception:
                    pass
        shutil.rmtree(workdir, ignore_errors=True)
        for rid in request_ids:
            for suffix in (".req", ".ans"):
                (hook_dir / "spool" / (rid + suffix)).unlink(missing_ok=True)
        if not hook_dir_existed:
            shutil.rmtree(hook_dir, ignore_errors=True)

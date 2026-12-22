"""Live: the Sessions page's action routes against a real background Claude Code session (card k109,
docs/architecture.md 6.9 "Darin arbeiten").

Runs only with HCCS_LIVE=1 (make test-live), in the style of tests/live/test_overview_live.py and
test_messenger_live.py: the real `claude` on this machine, "ssh" to it through tests/fake_ssh (the
`ssh_command` setting of a throwaway Hermes home), everything under .dev/. One target is started BY HAND with
`claude --bg` (Haiku, `dontAsk`, only SendMessage allowed, no MCP servers) in a throwaway project, told to
answer any message with PONG. A subprocess runs the pinned Hermes (.dev/venv) against the throwaway home and
drives the mounted dashboard app (page_actions_live_probe.py): `POST /send` gets a reply; `POST /stop`
without `confirm: true` (absent, and `false`) leaves the session running; with it the session stops. The
messenger of the send is a wrapper script around `claude` that records its pid: after the send it must be gone.

Clean-up in `finally`, whatever happens: the session is stopped and removed (`claude stop`, `claude rm`),
`claude agents --json` must not list it afterwards, no messenger is left, the throwaway folders and home are
removed. Permission answering is not covered live (tests/live/test_permission_live.py is the heavy one and the
answer path is the tool's own; the contract test has it against a fake host).

Decisions of the test writer (not of the maintainer): the registry is read from the throwaway home, so the
maintainer's Hermes home is never touched; the real HOME stays (the login shell of the "remote" needs it).
The target runs in a throwaway sub-folder of .dev/, which the maintainer has opened with Claude Code (a
parent folder trusted); if not, the test fails with the hint to open the repository once with `claude`.
Not exercised on Windows, not in a real Desktop or Webapp.
"""
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from fakes import PLUGIN_ID, PLUGINS_ENABLED, PLUGINS_ENTRY

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("HCCS_LIVE") != "1", reason="set HCCS_LIVE=1 to start real Claude Code sessions"),
]

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FAKE_SSH = HERE.parent / "fake_ssh"
VENV_PYTHON = ROOT / ".dev" / "venv" / "bin" / "python"
PROBE = HERE / "page_actions_live_probe.py"
ALIAS = "actions-box"
BACKGROUNDED = re.compile(r"backgrounded\W+([0-9a-f]{8})")
PONG_PROMPT = ("Du bist ein Testziel. Tu jetzt nichts weiter. Wenn dir eine andere Sitzung eine Nachricht "
               "schickt, antworte ihr mit SendMessage an genau den Absender (from) mit dem Text PONG und "
               "sonst nichts.")
WAIT_IDLE_S = 120


def agents():
    done = subprocess.run(["claude", "agents", "--json"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-500:]
    return {item["id"]: item for item in json.loads(done.stdout) if isinstance(item, dict) and "id" in item}


def alive(pid):
    try:
        state = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def test_send_gets_a_reply_and_stop_needs_the_confirm(capsys, tmp_path):
    claude = shutil.which("claude")
    if not claude:
        pytest.fail("HCCS_LIVE=1 but no claude on PATH")
    if not VENV_PYTHON.exists():
        pytest.fail("pinned Hermes venv missing: run `make dev-env`")

    run_id = uuid.uuid4().hex[:6]
    project = ROOT / ".dev" / ("page-actions-" + run_id)
    hermes_home = ROOT / ".dev" / "test-homes" / ("page-actions-live-" + run_id)
    for d in (project, hermes_home / "plugins"):
        d.mkdir(parents=True)
    (project / "CLAUDE.md").write_text("# Page actions project\n\nThrowaway folder of the hermes-claude-code-sessions "
                                       "page-actions check; it is removed after the run.\n", encoding="utf-8")
    pidfile = tmp_path / "messenger.pids"
    wrapper = tmp_path / "claude-bote"
    wrapper.write_text("#!/bin/sh\necho $$ >> %s\nexec %s \"$@\"\n" % (shlex.quote(str(pidfile)), shlex.quote(claude)))
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    (hermes_home / "plugins" / PLUGIN_ID).symlink_to(ROOT / "claude_code_sessions")
    (hermes_home / "claude-code-sessions.yaml").write_text(
        "hosts:\n  %s:\n    search_roots: [\"%s\"]\n    commands: [claude, \"%s\"]\n    messenger_command: \"%s\"\n"
        "entries:\n  live:\n    host: %s\n    path: %s\n    description: Throwaway project of the page-actions live check\n"
        "settings:\n  reply_wait_s: 90\n  messenger_timeout_s: 120\n"
        % (ALIAS, project.parent, wrapper, wrapper, ALIAS, project), encoding="utf-8")
    (hermes_home / "config.yaml").write_text(
        PLUGINS_ENABLED + PLUGINS_ENTRY +
        '      settings:\n        ssh_command: ["%s"]\n' % FAKE_SSH, encoding="utf-8")

    started, leftovers, failure = [], [], None
    try:
        done = subprocess.run([claude, "--bg", "-n", "hand-actions-" + run_id, "--model", "haiku", "--permission-mode",
                               "dontAsk", "--allowedTools", "SendMessage", "--strict-mcp-config", "--mcp-config",
                               '{"mcpServers":{}}', "--", PONG_PROMPT], cwd=project, capture_output=True, text=True,
                              timeout=120)
        text = done.stdout + done.stderr
        found = BACKGROUNDED.search(text)
        if found:
            started.append(found.group(1))
        if "Workspace not trusted" in text:
            pytest.fail("the project folder is not trusted; open %s once with `claude`. %s" % (ROOT, text))
        assert done.returncode == 0 and found, "claude --bg failed: %s" % text
        short_id = found.group(1)
        deadline = time.time() + WAIT_IDLE_S
        while True:  # judged on the read that ends the wait: a fresh session can go idle, then busy (k115)
            status = (agents().get(short_id) or {}).get("status")
            if status == "idle" or time.time() >= deadline:
                break
            time.sleep(2)
        assert status == "idle", "the target %s did not come to rest: %r" % (short_id, status)

        result_file = hermes_home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(hermes_home), "LIVE_SESSION": short_id, "LIVE_HOST": ALIAS}
        env.pop("FAKE_SSH_MODE", None)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=ROOT / ".dev" / "hermes-agent",
                             capture_output=True, text=True, timeout=900)
        assert run.returncode == 0 and result_file.exists(), run.stdout[-1500:] + run.stderr[-3000:]
        out = json.loads(result_file.read_text(encoding="utf-8"))
        assert out["loaded"], "Hermes did not load the package"
        for key in ("send", "stop_without_confirm", "stop_with_confirm_false", "stop_with_confirm"):
            assert key in out and "error" not in out[key], "%s: %s\n%s" % (key, out.get(key, {}).get("error"),
                                                                           out.get(key, {}).get("trace", ""))

        sent = out["send"]["value"]
        assert sent["status"] == 200, sent
        assert sent["json"]["status"] == "replied" and "PONG" in sent["json"]["reply"].upper(), sent["json"]

        for key in ("stop_without_confirm", "stop_with_confirm_false"):
            got = out[key]["value"]
            assert got["status"] in (400, 422), (key, got)
            assert got["still"] is not None and got["still"].get("state") != "stopped", \
                "%s: the session was stopped without the confirm: %r" % (key, got["still"])

        stopped = out["stop_with_confirm"]["value"]
        assert stopped["status"] == 200 and stopped["json"]["status"] == "ok", stopped
        assert stopped["after"] is None or stopped["after"].get("state") == "stopped", \
            "the session still runs after the confirmed stop: %r" % (stopped["after"],)

        pids = [int(x) for x in pidfile.read_text().split()] if pidfile.exists() else []
        assert len(pids) == 1, "expected exactly one messenger start, got %r" % pids
        deadline = time.time() + 10
        while alive(pids[0]) and time.time() < deadline:
            time.sleep(0.2)
        assert not alive(pids[0]), "the messenger of the send (pid %d) is still running" % pids[0]
    except BaseException as exc:
        failure = exc
        raise
    finally:
        for short_id in started:
            for verb in ("stop", "rm"):
                done = subprocess.run([claude, verb, short_id], capture_output=True, text=True, timeout=60)
                if done.returncode != 0 and not (verb == "rm" and "No session matching" in done.stderr + done.stdout):
                    leftovers.append("claude %s %s failed: %s" % (verb, short_id, (done.stderr or done.stdout)[-200:]))
        try:
            still = sorted(set(started) & set(agents()))
        except Exception as exc:  # noqa: BLE001
            still = []
            leftovers.append("claude agents --json failed: %r" % exc)
        if still:
            leftovers.append("sessions still listed: %s" % still)
        if pidfile.exists():
            for pid in [int(x) for x in pidfile.read_text().split()]:
                if alive(pid):
                    leftovers.append("messenger %d still running" % pid)
                    try:
                        os.kill(pid, 9)
                    except OSError:
                        pass
        shutil.rmtree(project, ignore_errors=True)
        shutil.rmtree(hermes_home, ignore_errors=True)
        if leftovers:
            with capsys.disabled():
                print("page-actions leftovers: %s" % leftovers)
            if failure is None:
                raise AssertionError("clean-up incomplete: %s" % leftovers)

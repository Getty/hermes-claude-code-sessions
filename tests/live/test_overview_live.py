"""Live acceptance under Linux: the overview of a real Claude Code session (card k106, architecture 6.9).

Runs only with HCCS_LIVE=1 (make test-live), in the style of tests/live/test_follow_live.py: the real
`claude` on this machine, "ssh" to it through tests/fake_ssh (the `ssh_command` setting of a throwaway
Hermes home), everything under .dev/. One session is started BY HAND with `claude --bg` in a throwaway
project (Haiku, a short `sleep`), never through the plugin. A subprocess runs the pinned Hermes
(.dev/venv) against the throwaway home (`plugins.enabled` in its config.yaml, registry file with one host
and one entry for the project), loads the plugin and reads, from the mounted dashboard app,
`GET /api/plugins/claude_code_sessions/overview` and the first frame of the WebSocket `/events`.

Checked: the session is in both, with its short id, name, folder, `entry` (the project's), `state` one of
Claude Code's, `tracking: foreign` (nobody asked the plugin to track it), `kind: claude`, and the host row
is reachable. Other sessions on this machine appear too and are not looked at.

Clean-up in `finally`, whatever happens: the session is stopped and removed (`claude stop`, `claude rm`),
`claude agents --json` must not list it afterwards, the throwaway folders and home are removed. Measurements
go to .dev/follow-measure/ (git-ignored).

Decisions of the test writer (not of the maintainer): the registry is read from the throwaway home, so the
maintainer's Hermes home is never touched; the real HOME stays (the login shell of the "remote" needs it).
Not exercised on Windows, not in a real Desktop or Webapp.
"""
import json
import os
import re
import shutil
import subprocess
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
FAKE_SSH = HERE.parent / "fake_ssh"
VENV_PYTHON = ROOT / ".dev" / "venv" / "bin" / "python"
PROBE = HERE / "overview_live_probe.py"
MEASURE_DIR = ROOT / ".dev" / "follow-measure"
ALIAS = "overview-box"
BACKGROUNDED = re.compile(r"backgrounded\W+([0-9a-f]{8})")
PROMPT = "Run exactly this shell command and nothing else: `sleep 45`. Then you are done."
WAIT_LISTED_S = 60


def agents():
    done = subprocess.run(["claude", "agents", "--json"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-500:]
    return {item["id"]: item for item in json.loads(done.stdout) if isinstance(item, dict) and "id" in item}


def test_a_real_session_is_in_the_overview_and_in_the_first_frame(capsys):
    claude = shutil.which("claude")
    if not claude:
        pytest.fail("HCCS_LIVE=1 but no claude on PATH")
    if not VENV_PYTHON.exists():
        pytest.fail("pinned Hermes venv missing: run `make dev-env`")

    run_id = uuid.uuid4().hex[:6]
    project = ROOT / ".dev" / ("overview-" + run_id)
    hermes_home = ROOT / ".dev" / "test-homes" / ("overview-live-" + run_id)
    for d in (project / ".claude", hermes_home / "plugins"):
        d.mkdir(parents=True)
    (project / "CLAUDE.md").write_text("# Overview project\n\nThrowaway folder of the hermes-claude-code-sessions "
                                       "overview check; it is removed after the run.\n", encoding="utf-8")
    (project / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"allow": ["Bash(sleep *)"]}}, indent=2) + "\n", encoding="utf-8")
    (hermes_home / "plugins" / "claude_code_sessions").symlink_to(ROOT / "claude_code_sessions")
    (hermes_home / "claude-code-sessions.yaml").write_text(
        "hosts:\n  %s:\n    search_roots: [\"%s\"]\n    commands: [claude]\nentries:\n  live:\n    host: %s\n"
        "    path: %s\n    description: Throwaway project of the overview live check\n"
        % (ALIAS, project.parent, ALIAS, project), encoding="utf-8")
    (hermes_home / "config.yaml").write_text(
        'plugins:\n  enabled: ["claude_code_sessions"]\n  entries:\n    claude_code_sessions:\n'
        '      settings:\n        ssh_command: ["%s"]\n' % FAKE_SSH, encoding="utf-8")

    started = []
    measure = {"run": run_id, "claude_version": None, "cleanup": {}}
    t0 = time.monotonic()
    failure = None
    try:
        measure["claude_version"] = subprocess.run([claude, "--version"], capture_output=True, text=True).stdout.strip()
        done = subprocess.run([claude, "--bg", "-n", "hand-overview-" + run_id, "--model", "haiku", "--permission-mode",
                               "default", "--", PROMPT], cwd=project, capture_output=True, text=True, timeout=120)
        text = done.stdout + done.stderr
        found = BACKGROUNDED.search(text)
        if found:
            started.append(found.group(1))
        if "Workspace not trusted" in text:
            pytest.fail("the project folder is not trusted; open %s once with `claude`. %s" % (ROOT, text))
        assert done.returncode == 0 and found, "claude --bg failed: %s" % text
        short_id = found.group(1)

        deadline = time.time() + WAIT_LISTED_S
        while short_id not in agents() and time.time() < deadline:
            time.sleep(1)
        assert short_id in agents(), "the session %s is not listed by claude agents" % short_id

        result_file = hermes_home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(hermes_home)}
        env.pop("FAKE_SSH_MODE", None)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=ROOT / ".dev" / "hermes-agent",
                             capture_output=True, text=True, timeout=300)
        assert run.returncode == 0 and result_file.exists(), run.stdout[-1500:] + run.stderr[-3000:]
        out = json.loads(result_file.read_text(encoding="utf-8"))
        assert out["loaded"], "Hermes did not load the package"
        for key in ("get_overview", "first_frame"):
            assert "error" not in out[key], "%s: %s\n%s" % (key, out[key]["error"], out[key].get("trace", ""))

        got = out["get_overview"]["value"]
        assert got["status"] == 200, got
        for label, payload in (("GET /overview", got["json"]), ("first frame", out["first_frame"]["value"])):
            assert payload["status"] == "ok", (label, payload)
            [row] = [h for h in payload["hosts"] if h["host"] == ALIAS]
            assert row["reachable"] is True and row["error"] is None, (label, row)
            mine = [s for s in row["sessions"] if s["id"] == short_id]
            assert len(mine) == 1, "%s does not show the started session %s" % (label, short_id)
            s = mine[0]
            assert s["name"] == "hand-overview-" + run_id
            assert os.path.realpath(s["folder"]) == os.path.realpath(project), s
            assert s["entry"] == "live" and s["tracking"] == "foreign" and s["kind"] == "claude", s
            assert s["state"] in ("working", "blocked", "done", "failed", "stopped"), s
            assert isinstance(s["startedAt"], int) and isinstance(s["ageS"], int) and s["ageS"] >= 0, s
            assert re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27}", s["sessionId"] or ""), s
        measure["found_in"] = ["get", "frame"]
    except BaseException as exc:
        failure = exc
        raise
    finally:
        leftovers = []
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
        shutil.rmtree(project, ignore_errors=True)
        shutil.rmtree(hermes_home, ignore_errors=True)
        measure["cleanup"] = {"started": len(started), "listed_after": len(still),
                              "throwaway_removed": not project.exists() and not hermes_home.exists()}
        measure["duration_s"] = round(time.monotonic() - t0, 1)
        measure["failed"] = None if failure is None else "%s: %s" % (type(failure).__name__, str(failure)[:300])
        MEASURE_DIR.mkdir(parents=True, exist_ok=True)
        (MEASURE_DIR / ("%s-overview-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), run_id))).write_text(
            json.dumps(measure, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        with capsys.disabled():
            print("\noverview measurements: " + json.dumps(measure, ensure_ascii=False, default=str))
            if leftovers:
                print("overview leftovers: %s" % leftovers)
        if leftovers and failure is None:
            raise AssertionError("clean-up incomplete: %s" % leftovers)

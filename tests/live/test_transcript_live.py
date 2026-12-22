"""Live acceptance under Linux: reading along with a real Claude Code session (card k108, architecture 6.9
"Mitlesen"; message model of k131; `messages`, `more` of k142, architecture 6.11).

Runs only with HCCS_LIVE=1 (make test-live), in the style of tests/live/test_overview_live.py: the real
`claude` on this machine, "ssh" to it through tests/fake_ssh (the `ssh_command` setting of a throwaway
Hermes home), everything under .dev/. One session is started BY HAND with `claude --bg` in a throwaway
project (Haiku, a prompt that asks for one fixed word and no tool), never through the plugin. A subprocess
runs the pinned Hermes (.dev/venv) against the throwaway home (`plugins.enabled` in its config.yaml, a
registry file with one host and one entry), loads the plugin and reads, from the mounted dashboard app,
`GET /api/plugins/claude-code-sessions/transcript?host=<alias>&session=<short id>`: without a mark until the
reply is in, then from that read's mark, then from the next mark, then with `messages=1`.

Checked: the first read (the last 10 messages: all of this short conversation, so `omitted` and `more` are
False) shows the user's prompt as a `user` entry and the reply as an `assistant` entry holding the word,
each `{line, kind, text}`, with no tool call or result; `messages=1` shows the reply without the prompt and
says `omitted` and `more`; a read from the first read's mark returns no entry of the first one (no
duplicates; the mark never moves back); and so does the next. Entries are in line order, `line`s
are positive integers, the answer names the host and the session's short id.

Clean-up in `finally`, whatever happens: the session is stopped and removed (`claude stop`, `claude rm`),
`claude agents --json` must not list it afterwards, the throwaway folders and home are removed.
Measurements go to .dev/follow-measure/ (git-ignored).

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

from fakes import PLUGIN_ID, PLUGINS_ENABLED, PLUGINS_ENTRY

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("HCCS_LIVE") != "1", reason="set HCCS_LIVE=1 to start real Claude Code sessions"),
]

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FAKE_SSH = HERE.parent / "fake_ssh"
VENV_PYTHON = ROOT / ".dev" / "venv" / "bin" / "python"
PROBE = HERE / "transcript_live_probe.py"
MEASURE_DIR = ROOT / ".dev" / "follow-measure"
ALIAS = "transcript-box"
BACKGROUNDED = re.compile(r"backgrounded\W+([0-9a-f]{8})")
WAIT_LISTED_S = 60


def agents():
    done = subprocess.run(["claude", "agents", "--json"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-500:]
    return {item["id"]: item for item in json.loads(done.stdout) if isinstance(item, dict) and "id" in item}


def test_a_real_session_is_read_along_without_duplicates(capsys):
    claude = shutil.which("claude")
    if not claude:
        pytest.fail("HCCS_LIVE=1 but no claude on PATH")
    if not VENV_PYTHON.exists():
        pytest.fail("pinned Hermes venv missing: run `make dev-env`")

    run_id = uuid.uuid4().hex[:6]
    word = "HCCS-PONG-" + run_id.upper()
    prompt = "Reply with exactly this word and nothing else: %s. Do not use any tool." % word
    project = ROOT / ".dev" / ("transcript-" + run_id)
    hermes_home = ROOT / ".dev" / "test-homes" / ("transcript-live-" + run_id)
    for d in (project / ".claude", hermes_home / "plugins"):
        d.mkdir(parents=True)
    (project / "CLAUDE.md").write_text("# Transcript project\n\nThrowaway folder of the hermes-claude-code-sessions "
                                       "read-along check; it is removed after the run.\n", encoding="utf-8")
    (hermes_home / "plugins" / PLUGIN_ID).symlink_to(ROOT / "claude_code_sessions")
    (hermes_home / "claude-code-sessions.yaml").write_text(
        "hosts:\n  %s:\n    search_roots: [\"%s\"]\n    commands: [claude]\nentries:\n  live:\n    host: %s\n"
        "    path: %s\n    description: Throwaway project of the read-along live check\n"
        % (ALIAS, project.parent, ALIAS, project), encoding="utf-8")
    (hermes_home / "config.yaml").write_text(
        PLUGINS_ENABLED + PLUGINS_ENTRY +
        '      settings:\n        ssh_command: ["%s"]\n' % FAKE_SSH, encoding="utf-8")

    started = []
    measure = {"run": run_id, "claude_version": None, "cleanup": {}}
    t0 = time.monotonic()
    failure = None
    try:
        measure["claude_version"] = subprocess.run([claude, "--version"], capture_output=True, text=True).stdout.strip()
        done = subprocess.run([claude, "--bg", "-n", "hand-transcript-" + run_id, "--model", "haiku", "--permission-mode",
                               "default", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--", prompt],
                              cwd=project, capture_output=True, text=True, timeout=120)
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
        env = {**os.environ, "HERMES_HOME": str(hermes_home), "LIVE_HOST": ALIAS, "LIVE_SESSION": short_id,
               "LIVE_TOKEN": word}
        env.pop("FAKE_SSH_MODE", None)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=ROOT / ".dev" / "hermes-agent",
                             capture_output=True, text=True, timeout=400)
        assert run.returncode == 0 and result_file.exists(), run.stdout[-1500:] + run.stderr[-3000:]
        out = json.loads(result_file.read_text(encoding="utf-8"))
        assert out["loaded"], "Hermes did not load the package"
        assert "error" not in out, "%s\n%s" % (out["error"], out.get("trace", ""))

        first = out["first"]["value"]
        assert first["status"] == 200, "GET /transcript answered %s: %s" % (first["status"], first["json"])
        data = first["json"]
        assert data["status"] == "ok" and data["host"] == ALIAS and data["session"] == short_id, data
        entries = data["entries"]
        assert all(isinstance(e["line"], int) and e["line"] > 0 for e in entries), entries
        assert [e["line"] for e in entries] == sorted(e["line"] for e in entries), "entries are not in line order"
        assert any(e["kind"] == "user" and word in e["text"] for e in entries), "the prompt is not a user entry: %s" % entries
        assert any(e["kind"] == "assistant" and word in e["text"] for e in entries), \
            "the reply is not an assistant entry (after %s polls): %s" % (out["first"]["polls"], entries)
        assert {e["kind"] for e in entries} <= {"user", "assistant", "notice"}, "a tool call or result: %s" % entries
        assert all(set(e) == {"line", "kind", "text"} for e in entries), entries
        assert data["omitted"] is False and data["more"] is False, data
        assert isinstance(data["mark"], int) and data["mark"] >= max(e["line"] for e in entries) and data["reset"] is False

        seen = {e["line"] for e in entries}
        last_mark = data["mark"]
        for label in ("second", "third"):
            step = out[label]["value"]
            assert step["status"] == 200, "%s read answered %s: %s" % (label, step["status"], step["json"])
            more = step["json"]
            assert more["reset"] is False, (label, more)
            assert more["mark"] >= last_mark, "the mark moved back in the %s read: %s -> %s" % (label, last_mark, more["mark"])
            duplicates = seen & {e["line"] for e in more["entries"]}
            assert not duplicates, "the %s read repeats lines %s" % (label, sorted(duplicates))
            seen |= {e["line"] for e in more["entries"]}
            last_mark = more["mark"]
        one = out["one"]["value"]
        assert one["status"] == 200, "GET /transcript?messages=1 answered %s: %s" % (one["status"], one["json"])
        last = one["json"]
        said = [(e["kind"], e["text"]) for e in last["entries"] if e["kind"] != "notice"]
        assert len(said) == 1 and said[0][0] == "assistant" and word in said[0][1], "not the last message: %s" % said
        assert last["omitted"] is True and last["more"] is True, last
        measure["polls"] = out["first"]["polls"]
        measure["entries"] = len(entries)
        measure["marks"] = [data["mark"], out["second"]["value"]["json"]["mark"], out["third"]["value"]["json"]["mark"]]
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
        (MEASURE_DIR / ("%s-transcript-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), run_id))).write_text(
            json.dumps(measure, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        with capsys.disabled():
            print("\ntranscript measurements: " + json.dumps(measure, ensure_ascii=False, default=str))
            if leftovers:
                print("transcript leftovers: %s" % leftovers)
        if leftovers and failure is None:
            raise AssertionError("clean-up incomplete: %s" % leftovers)

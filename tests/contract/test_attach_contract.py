"""`GET /attach` of the Sessions page's backend at the pinned Hermes (card k110, docs/architecture.md 6.9
"Fremde Sitzung wartet", docs/hermes-interfaces.md 8f).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway HERMES_HOME under
.dev/test-homes/ whose config.yaml enables the package and sets `ssh_command` (tests/fake_ssh); attach_probe.py
loads the plugin as Hermes does and drives Hermes' dashboard app in-process (the setup of
test_transcript_contract.py). The registry names one POSIX host `box1`; its `claude` is a fake that prints a
fixed `claude agents --json`. No real Claude Code session; the maintainer's own Hermes home is never touched.
Not exercised on Windows (the backend here is Linux: the POSIX quoting is what these tests see; the PowerShell
form and the Windows host kind are in tests/unit/test_attach_command.py), not against a real Desktop or Webapp.

Decisions of the test writer (not of the maintainer); the worker takes these (see tests/unit/test_attach_route.py):
- `GET /api/plugins/claude_code_sessions/attach?host=<alias>&session=<wanted>` answers `{"status": "ok",
  "host": <alias>, "session": <the listed short id>, "command": <str>}`. `command` is
  `attach.attach_command(<the setting ssh_command>, <alias>, <the registry host's os>, <short id>,
  backend_os=attach.backend_os())`: here the fake ssh path, `-t box1 --`, and one login-shell word.
- `session` is resolved like `/transcript`: short id, name or UUID of a session the host lists; the command
  carries the listed short id, never the query's text. Unknown host or unlisted session: `404`, and for an
  unknown host no ssh at all. A host that does not answer: `502`. Missing parameter: `422`. No token: `401`.
- A listing younger than 5 s is reused (overview.REUSE_S), so a host that went down answers 200 from that
  listing until it is stale; the probe lets it go stale before it asks for the 502.
- The route does not run `claude attach` (nothing may attach on the host: a session through the backend would
  have no terminal); the only ssh call it causes is the listing.
"""
from __future__ import annotations

import json
import os
import shlex
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from fakes import (
    FAKE_SSH_WORDS,
    hermes_cwd,
    hermes_missing_reason,
    hermes_python,
    link_package,
    profile_path_line,
    ssh_command_setting,
    write_lf,
    write_script,
)

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = hermes_python()
PROBE = Path(__file__).with_name("attach_probe.py")
PREFIX = "/api/plugins/claude_code_sessions"

UUID_ALPHA = "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"
UUID_SCRATCH = "7e1d94a3-2b6c-4f08-a5d7-91c4e0b83f26"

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
AGENTS = [
    {"id": "3f9a1c20", "pid": 48211, "cwd": "/srv/dev/alpha", "kind": "background", "startedAt": 1796700000000,
     "sessionId": UUID_ALPHA, "name": "hermes-alpha-1a2b", "state": "working", "status": "busy"},
    {"id": "c07be455", "pid": 48377, "cwd": "/srv/scratch", "kind": "interactive", "startedAt": 1796700100000,
     "sessionId": UUID_SCRATCH, "name": "scratch", "state": "blocked", "status": "idle",
     "waitingFor": "permission prompt"},
]
FAKE_CLAUDE = """#!/bin/sh
case "$1" in
  agents) cat "$FAKE_CLAUDE_AGENTS" ;;
  *) echo "fake claude: unexpected $*" >&2; exit 1 ;;
esac
"""


@pytest.fixture(scope="module")
def probe():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="attach-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / "claude_code_sessions", PACKAGE)
        user = home / "user-home"
        bindir = home / "bin"
        user.mkdir()
        bindir.mkdir()
        claude = bindir / "claude"
        write_script(claude, FAKE_CLAUDE)
        write_lf(user / ".bash_profile", profile_path_line(bindir))
        (home / "agents.json").write_text(json.dumps(AGENTS), encoding="utf-8")
        (home / "claude-code-sessions.yaml").write_text(REGISTRY, encoding="utf-8")
        (home / "config.yaml").write_text(
            'plugins:\n  enabled: ["claude_code_sessions"]\n  entries:\n    claude_code_sessions:\n'
            '      settings:\n        ssh_command: %s\n' % ssh_command_setting(FAKE_SSH_WORDS), encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home), "HOME": str(user), "FAKE_CLAUDE_AGENTS": str(home / "agents.json"),
               "FAKE_SSH_LOG": str(home / "ssh.log")}
        env.pop("FAKE_SSH_MODE", None)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=hermes_cwd(),
                             capture_output=True, text=True, timeout=600)
        assert run.returncode == 0 and result_file.exists(), (run.stdout[-1500:] + run.stderr[-3000:])
        yield json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


def value(out, name):
    assert out.get("loaded"), "Hermes did not load the package"
    assert name in out, f"probe did not reach {name!r}: {sorted(out)}"
    step = out[name]
    assert "error" not in step, f"{name}: {step['error']}\n{step.get('trace', '')}"
    return step["value"]


def mounted(probe):
    """A refusal counts only on a route that exists: Hermes' catch-all answers a missing route 404 too."""
    assert any(r["path"] == PREFIX + "/attach" and "GET" in r["methods"] for r in value(probe, "routes")), \
        "the /attach route is not mounted"


def attaches(ssh_calls):
    """The ssh calls that ran `claude attach`: there must be none."""
    return [c for c in ssh_calls if "attach" in c]


def ps_words(line):
    """The words of a PowerShell line as the plugin quotes it for a Windows backend (attach.py): an
    optional `& `, bare words, and single-quoted words whose own quote is doubled."""
    line = line[2:] if line.startswith("& ") else line
    return [t[1:-1].replace("''", "'") if t.startswith("'") else t
            for t in re.findall(r"'(?:[^']|'')*'|[^\s']+", line)]


def check_command(command, session):
    # Not exercised on Windows: the PowerShell branch is read from attach.py's quoting rules.
    words = ps_words(command) if sys.platform == "win32" else shlex.split(command)
    head = [*FAKE_SSH_WORDS, "-t", "box1", "--"]
    assert words[:len(head)] == head, words
    rest = words[len(head):]
    assert len(rest) == 1 and shlex.split(rest[0]) == ["bash", "-lc", "claude attach " + session], words
    assert "\n" not in command


def test_the_attach_route_is_mounted_as_a_get_route(probe):
    mounted(probe)


def test_without_a_token_the_route_is_refused_and_asks_nothing(probe):
    mounted(probe)
    got = value(probe, "without_token")
    assert got["status"] == 401, got
    assert got["ssh"] == []


def test_a_listed_session_answers_with_the_command_built_from_the_setting(probe):
    got = value(probe, "by_short_id")
    assert got["status"] == 200, got
    data = got["json"]
    assert data["status"] == "ok" and data["host"] == "box1" and data["session"] == "3f9a1c20"
    check_command(data["command"], "3f9a1c20")
    assert attaches(got["ssh"]) == [], got["ssh"]


@pytest.mark.parametrize("step", ["by_name", "by_uuid"])
def test_the_command_carries_the_listed_short_id_when_asked_by_name_or_uuid(probe, step):
    got = value(probe, step)
    assert got["status"] == 200, got
    assert got["json"]["session"] == "3f9a1c20"
    check_command(got["json"]["command"], "3f9a1c20")


def test_another_session_gets_its_own_id_in_the_command(probe):
    got = value(probe, "blocked_session")
    assert got["status"] == 200, got
    assert got["json"]["session"] == "c07be455"
    check_command(got["json"]["command"], "c07be455")


def test_a_host_that_is_not_in_the_registry_is_404_and_no_ssh_runs(probe):
    mounted(probe)
    got = value(probe, "unknown_host")
    assert got["status"] == 404, got
    assert got["ssh"] == []


def test_a_hostile_host_value_is_an_unknown_host_and_no_ssh_runs(probe):
    mounted(probe)
    for host, got in value(probe, "hostile_hosts").items():
        assert got["status"] == 404, (host, got)
        assert got["ssh"] == [], (host, got["ssh"])


def test_a_session_the_host_does_not_list_is_404_with_no_command(probe):
    mounted(probe)
    got = value(probe, "unlisted_session")
    assert got["status"] == 404, got
    assert "command" not in json.dumps(got["json"]), got


def test_a_hostile_session_value_never_reaches_a_command_line(probe):
    mounted(probe)
    for wanted, got in value(probe, "hostile_sessions").items():
        assert got["status"] in (404, 422), (wanted, got)
        assert "command" not in json.dumps(got["json"]), (wanted, got)
        assert attaches(got["ssh"]) == [], (wanted, got["ssh"])


def test_a_request_without_host_or_without_session_is_422_and_no_ssh_runs(probe):
    mounted(probe)
    for name, got in value(probe, "missing_params").items():
        assert got["status"] == 422, (name, got)
        assert got["ssh"] == [], (name, got["ssh"])


def test_a_host_that_does_not_answer_is_a_502_with_no_command(probe):
    mounted(probe)
    got = value(probe, "host_down")
    assert got["status"] == 502, got
    assert "command" not in json.dumps(got["json"]), got

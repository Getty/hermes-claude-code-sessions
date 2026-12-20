"""`GET /transcript` of the Sessions page's backend at the pinned Hermes (card k108, docs/architecture.md 6.9
"Mitlesen", docs/hermes-interfaces.md 8f).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway HERMES_HOME
under .dev/test-homes/ whose config.yaml enables the package (`plugins.enabled`) and whose plugins/ folder
links to the package in this repository (the setup of test_overview_contract.py). transcript_probe.py loads
the plugin as Hermes does and drives Hermes' dashboard app in-process (FastAPI TestClient, loopback peer).
The home's registry names one host `box1`; its ssh is tests/fake_ssh and its `claude` a fake that prints a
fixed `claude agents --json`; the transcripts are hand-written files under the throwaway HOME. No real
Claude Code session, nothing leaves this machine, the maintainer's own Hermes home is never touched.

Not exercised on Windows, not against a real Desktop or Webapp session.

Decisions of the test writer (not of the maintainer); the worker takes these:
- `GET /api/plugins/claude_code_sessions/transcript?host=<alias>&session=<wanted>[&after=<int >= 0>]`
  answers `{"status": "ok", "host": <alias>, "session": <the listed short id>, "entries": [...], "mark": N,
  "reset": bool}`; entry and mark semantics are those of `transcript.read_entries`
  (tests/unit/test_transcript_entries.py).
- `host` must be an alias of the calling profile's registry, else `404`, no ssh at all. `session` is
  resolved against what that host lists (`claude agents --json`) by short id, name or UUID, else `404`;
  the transcript path comes from the listing's `cwd` and `sessionId` (checked as a UUID), never from the
  query. A listed session with an unusable `sessionId`, or a host that does not answer, or a transcript
  that cannot be read: an error status (`>= 400`, `502` for the host and the transcript), never `200`.
- A missing `host` or `session` or an `after` that is not an integer >= 0: `422`, no ssh.
- No token: `401` (Hermes' own gate, as for `/overview`).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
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
PROBE = Path(__file__).with_name("transcript_probe.py")
PREFIX = "/api/plugins/claude_code_sessions"

UUID_ALPHA = "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"
UUID_SCRATCH = "7e1d94a3-2b6c-4f08-a5d7-91c4e0b83f26"
SECRET_CMD = "SECRET-COMMAND-4711"
SECRET_OUT = "SECRET-RESULT-4711"
HOSTILE = '<img src=x onerror=alert(1)> [x](http://evil.example)'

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
    {"id": "bad00001", "pid": 48400, "cwd": "/srv/dev/alpha", "kind": "background", "startedAt": 1796700200000,
     "sessionId": "../../../etc/passwd", "name": "odd", "state": "working", "status": "busy"},
]
FAKE_CLAUDE = """#!/bin/sh
case "$1" in
  agents) cat "$FAKE_CLAUDE_AGENTS" ;;
  *) echo "fake claude: unexpected $*" >&2; exit 1 ;;
esac
"""


def line(kind, **fields):
    return json.dumps({"type": kind, **fields})


def msg(kind, content):
    return line(kind, message={"role": kind, "content": content})


ALPHA = [
    line("summary", summary="old"),                                                                     # 1
    msg("user", "Fix the build " + HOSTILE),                                                            # 2
    msg("assistant", [{"type": "text", "text": "I will look."}]),                                       # 3
    msg("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": SECRET_CMD}}]),  # 4
    msg("user", [{"type": "tool_result", "tool_use_id": "t1", "content": SECRET_OUT}]),                 # 5
    msg("assistant", [{"type": "text", "text": "Done. [x](http://evil.example)"}]),                     # 6
    line("system", content="end"),                                                                      # 7
]
APPENDED = [msg("user", "and the tests?"), msg("assistant", [{"type": "text", "text": "Green."}])]      # 8, 9
SCRATCH = [msg("user", "scratch question"), msg("assistant", [{"type": "text", "text": "scratch answer"}])]


@pytest.fixture(scope="module")
def probe():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="transcript-", dir=DEV / "test-homes"))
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
        projects = user / ".claude" / "projects"
        for folder, sid, lines in (("-srv-dev-alpha", UUID_ALPHA, ALPHA), ("-srv-scratch", UUID_SCRATCH, SCRATCH)):
            (projects / folder).mkdir(parents=True)
            (projects / folder / (sid + ".jsonl")).write_text("".join(x + "\n" for x in lines), encoding="utf-8")
        (home / "append.jsonl").write_text("".join(x + "\n" for x in APPENDED), encoding="utf-8")
        (home / "agents.json").write_text(json.dumps(AGENTS), encoding="utf-8")
        (home / "claude-code-sessions.yaml").write_text(REGISTRY, encoding="utf-8")
        (home / "config.yaml").write_text(
            'plugins:\n  enabled: ["claude_code_sessions"]\n  entries:\n    claude_code_sessions:\n'
            '      settings:\n        ssh_command: %s\n' % ssh_command_setting(FAKE_SSH_WORDS), encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home), "HOME": str(user), "FAKE_CLAUDE_AGENTS": str(home / "agents.json"),
               "FAKE_SSH_LOG": str(home / "ssh.log"),
               "TRANSCRIPT_FILE": str(projects / "-srv-dev-alpha" / (UUID_ALPHA + ".jsonl")),
               "TRANSCRIPT_APPEND": str(home / "append.jsonl")}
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
    assert any(r["path"] == PREFIX + "/transcript" and "GET" in r["methods"] for r in value(probe, "routes")), \
        "the /transcript route is not mounted"


def tailed(ssh_calls):
    """The ssh calls that read a transcript."""
    return [c for c in ssh_calls if "projects" in c or "tail" in c]


def texts(entries):
    return [(e["line"], e["kind"], e.get("text", e.get("name"))) for e in entries]


EXPECTED_FIRST = [
    (2, "user", "Fix the build " + HOSTILE),
    (3, "assistant", "I will look."),
    (4, "tool", "Bash"),
    (6, "assistant", "Done. [x](http://evil.example)"),
]


# --- the route and its gate ----------------------------------------------------------------


def test_the_transcript_route_is_mounted_as_a_get_route(probe):
    routes = {r["path"]: r for r in value(probe, "routes")}
    assert PREFIX + "/transcript" in routes, sorted(routes)
    assert "GET" in routes[PREFIX + "/transcript"]["methods"]


def test_without_a_token_the_route_is_refused_and_reads_nothing(probe):
    assert any(r["path"] == PREFIX + "/transcript" for r in value(probe, "routes")), "the /transcript route is not mounted"
    got = value(probe, "without_token")
    assert got["status"] == 401, got
    assert got["ssh"] == []


# --- reading ---------------------------------------------------------------------------------


def test_a_listed_session_answers_with_its_conversation_from_its_transcript(probe):
    got = value(probe, "by_short_id")
    assert got["status"] == 200, got
    data = got["json"]
    assert data["status"] == "ok" and data["host"] == "box1" and data["session"] == "3f9a1c20"
    assert texts(data["entries"]) == EXPECTED_FIRST
    assert data["mark"] == 7 and data["reset"] is False


def test_markup_in_the_session_text_is_returned_as_it_is(probe):
    data = value(probe, "by_short_id")["json"]
    assert data["entries"][0]["text"].endswith(HOSTILE)


def test_a_tool_call_has_its_name_only_and_no_input_or_result_leaves_the_host(probe):
    got = value(probe, "by_short_id")
    assert got["status"] == 200
    dump = json.dumps(got["json"])
    assert SECRET_CMD not in dump and SECRET_OUT not in dump
    assert {"line": 4, "kind": "tool", "name": "Bash"} in got["json"]["entries"]


@pytest.mark.parametrize("step", ["by_name", "by_uuid"])
def test_the_session_is_found_by_name_or_uuid_as_well(probe, step):
    got = value(probe, step)
    assert got["status"] == 200, got
    assert got["json"]["session"] == "3f9a1c20", "the answer names the listed short id"
    assert texts(got["json"]["entries"]) == EXPECTED_FIRST


def test_another_session_reads_its_own_transcript(probe):
    got = value(probe, "other_session")
    assert got["status"] == 200, got
    assert texts(got["json"]["entries"]) == [(1, "user", "scratch question"), (2, "assistant", "scratch answer")]
    assert got["json"]["session"] == "c07be455"


def test_from_the_mark_with_nothing_new_nothing_comes_back(probe):
    got = value(probe, "from_the_mark_nothing_new")
    assert got["status"] == 200, got
    assert got["json"]["entries"] == [] and got["json"]["mark"] == 7 and got["json"]["reset"] is False


def test_from_the_mark_only_what_was_appended_comes_back(probe):
    got = value(probe, "from_the_mark_after_an_append")
    assert got["status"] == 200, got
    assert texts(got["json"]["entries"]) == [(8, "user", "and the tests?"), (9, "assistant", "Green.")]
    assert got["json"]["mark"] == 9 and got["json"]["reset"] is False


def test_a_mark_past_the_end_says_reset_and_returns_a_fresh_tail(probe):
    got = value(probe, "mark_past_the_end")
    assert got["status"] == 200, got
    assert got["json"]["reset"] is True and got["json"]["mark"] == 9
    assert [e["line"] for e in got["json"]["entries"]] == [2, 3, 4, 6, 8, 9]


# --- what the route will not do --------------------------------------------------------------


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


def test_a_session_the_host_does_not_list_is_404_and_no_transcript_is_read(probe):
    mounted(probe)
    got = value(probe, "unlisted_session")
    assert got["status"] == 404, got
    assert tailed(got["ssh"]) == [], got["ssh"]


def test_a_hostile_session_value_reads_no_path_built_from_it(probe):
    mounted(probe)
    for wanted, got in value(probe, "hostile_sessions").items():
        assert got["status"] in (404, 422), (wanted, got)
        assert tailed(got["ssh"]) == [], (wanted, got["ssh"])
        assert "passwd" not in " ".join(got["ssh"]), (wanted, got["ssh"])


def test_a_listed_session_with_an_id_that_is_not_a_uuid_reads_nothing(probe):
    mounted(probe)
    got = value(probe, "listed_with_an_unusable_uuid")
    assert got["status"] >= 400, got
    assert tailed(got["ssh"]) == [] and "passwd" not in " ".join(got["ssh"]), got["ssh"]


def test_a_mark_that_is_not_a_non_negative_integer_is_422_and_no_ssh_runs(probe):
    for after, got in value(probe, "bad_marks").items():
        assert got["status"] == 422, (after, got)
        assert got["ssh"] == [], (after, got["ssh"])


def test_a_request_without_host_or_without_session_is_422_and_no_ssh_runs(probe):
    for name, got in value(probe, "missing_params").items():
        assert got["status"] == 422, (name, got)
        assert got["ssh"] == [], (name, got["ssh"])


def test_a_host_that_does_not_answer_is_a_502_not_an_empty_conversation(probe):
    got = value(probe, "host_down")
    assert got["status"] == 502, got
    assert "entries" not in (got["json"] if isinstance(got["json"], dict) else {}), got

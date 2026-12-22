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
- `GET /api/plugins/claude-code-sessions/transcript?host=<alias>&session=<wanted>[&after=<int >= 0>][&messages=<1..100>]`
  answers `{"status": "ok", "host": <alias>, "session": <the listed short id>, "entries": [...], "mark": N,
  "reset": bool, "omitted": bool, "more": bool}` (k142: `messages` counts the page's units, default 10,
  tests/unit/test_transcript_units.py); entry and mark semantics are those of `transcript.read_entries`
  (tests/unit/test_transcript_entries.py, shapes in tests/unit/test_transcript_messages.py; card k131: the last
  100 messages, a tool call with id/name/summary/input, its result as an entry of its own, input and result
  cut to TEXT_CAP before HTTP, noise hidden on the host). Adapted by k131 from the k108 claims: a tool call
  no longer has its name only, its result now crosses the route (cut), `omitted` is part of the answer.
- `host` must be an alias of the calling profile's registry, else `404`, no ssh at all. `session` is
  resolved against what that host lists (`claude agents --json`) by short id, name or UUID, else `404`;
  the transcript path comes from the listing's `cwd` and `sessionId` (checked as a UUID), never from the
  query. A listed session with an unusable `sessionId`, or a host that does not answer, or a transcript
  that cannot be read: an error status (`>= 400`, `502` for the host and the transcript), never `200`.
- A missing `host` or `session`, an `after` that is not an integer >= 0 or a `messages` that is not an integer
  from 1 to 100: `422`, no ssh.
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
    PLUGIN_ID,
    ROUTE_PREFIX,
    PLUGINS_ENABLED,
    PLUGINS_ENTRY,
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
PREFIX = ROUTE_PREFIX

UUID_ALPHA = "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"
UUID_SCRATCH = "7e1d94a3-2b6c-4f08-a5d7-91c4e0b83f26"
UUID_NOISE = "5c2a8e47-1d90-4b36-8f5e-a3b7c6d20e19"
UUID_MANY = "9a4f7b13-6e82-4d05-b1c8-2f3e5a70d946"
TEXT_CAP = 4000
NOISE_SECRETS = ("THINKING-SECRET", "REMINDER-SECRET", "INLINE-SECRET", "TOOLUSERESULT-SECRET")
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
    {"id": "d0153e01", "pid": 48500, "cwd": "/srv/noise", "kind": "background", "startedAt": 1796700300000,
     "sessionId": UUID_NOISE, "name": "noisy", "state": "working", "status": "busy"},
    {"id": "a11b0c02", "pid": 48600, "cwd": "/srv/many", "kind": "background", "startedAt": 1796700400000,
     "sessionId": UUID_MANY, "name": "many", "state": "working", "status": "busy"},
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
NOISE = [
    msg("user", "hello"),                                                                               # 1
    line("user", isMeta=True, message={"role": "user", "content": "<system-reminder>REMINDER-SECRET</system-reminder>"}),  # 2
    msg("assistant", [{"type": "thinking", "thinking": "THINKING-SECRET"}, {"type": "text", "text": "ok"}]),  # 3
    msg("assistant", [{"type": "tool_use", "id": "t9", "name": "Read",
                       "input": {"file_path": "/srv/noise/a.txt", "note": "A" * 10000}}]),               # 4
    line("user", toolUseResult={"stdout": "TOOLUSERESULT-SECRET"},
         message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t9", "content": "B" * 10000}]}),  # 5
    msg("user", "before <system-reminder>INLINE-SECRET</system-reminder> after"),                        # 6
]
MANY = [msg("user", "m%d" % i) for i in range(1, 102)]                                                   # 101 messages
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
        link_package(home / "plugins" / PLUGIN_ID, PACKAGE)
        user = home / "user-home"
        bindir = home / "bin"
        user.mkdir()
        bindir.mkdir()
        claude = bindir / "claude"
        write_script(claude, FAKE_CLAUDE)
        write_lf(user / ".bash_profile", profile_path_line(bindir))
        projects = user / ".claude" / "projects"
        for folder, sid, lines in (("-srv-dev-alpha", UUID_ALPHA, ALPHA), ("-srv-scratch", UUID_SCRATCH, SCRATCH),
                                   ("-srv-noise", UUID_NOISE, NOISE), ("-srv-many", UUID_MANY, MANY)):
            (projects / folder).mkdir(parents=True)
            (projects / folder / (sid + ".jsonl")).write_text("".join(x + "\n" for x in lines), encoding="utf-8")
        (home / "append.jsonl").write_text("".join(x + "\n" for x in APPENDED), encoding="utf-8")
        (home / "agents.json").write_text(json.dumps(AGENTS), encoding="utf-8")
        (home / "claude-code-sessions.yaml").write_text(REGISTRY, encoding="utf-8")
        (home / "config.yaml").write_text(
            PLUGINS_ENABLED + PLUGINS_ENTRY +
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
    (5, "result", SECRET_OUT),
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
    assert data["mark"] == 7 and data["reset"] is False and data["omitted"] is False and data["more"] is False


def test_markup_in_the_session_text_is_returned_as_it_is(probe):
    data = value(probe, "by_short_id")["json"]
    assert data["entries"][0]["text"].endswith(HOSTILE)


def test_a_tool_call_crosses_the_route_with_id_name_summary_and_input_and_its_result_pairs_by_id(probe):
    data = value(probe, "by_short_id")["json"]
    call = next(e for e in data["entries"] if e["kind"] == "tool")
    assert (call["line"], call["id"], call["name"], call["summary"]) == (4, "t1", "Bash", SECRET_CMD)
    assert SECRET_CMD in call["input"]
    res = next(e for e in data["entries"] if e["kind"] == "result")
    assert res == {"line": 5, "kind": "result", "toolUseId": "t1", "text": SECRET_OUT, "isError": False}


def test_a_long_tool_input_and_a_long_tool_result_leave_the_host_cut_with_a_note(probe):
    got = value(probe, "noise_session")
    assert got["status"] == 200, got
    entries = got["json"]["entries"]
    call = next(e for e in entries if e["kind"] == "tool")
    assert call["name"] == "Read" and call["summary"] == "/srv/noise/a.txt"
    assert "A" * 100 in call["input"] and "A" * (TEXT_CAP + 1) not in call["input"]
    assert TEXT_CAP < len(call["input"]) <= TEXT_CAP + 200, "cut at TEXT_CAP plus a note"
    res = next(e for e in entries if e["kind"] == "result")
    assert res["toolUseId"] == call["id"] and res["isError"] is False
    assert res["text"].startswith("B" * TEXT_CAP) and "B" * (TEXT_CAP + 1) not in res["text"]
    assert TEXT_CAP < len(res["text"]) <= TEXT_CAP + 200, "cut at TEXT_CAP plus a note"
    assert "6000" in res["text"][TEXT_CAP:], "the note says how many characters were left out"
    assert len(json.dumps(got["json"])) < 3 * TEXT_CAP, "the 20000 characters did not cross the route"


def test_system_reminders_thinking_and_the_raw_tool_result_do_not_leave_the_host(probe):
    got = value(probe, "noise_session")
    assert got["status"] == 200, got
    dump = json.dumps(got["json"])
    for secret in NOISE_SECRETS:
        assert secret not in dump, secret
    assert texts([e for e in got["json"]["entries"] if e["kind"] in ("user", "assistant")]) == [
        (1, "user", "hello"), (3, "assistant", "ok"), (6, "user", got["json"]["entries"][-1]["text"])]
    assert got["json"]["entries"][-1]["text"].startswith("before") and got["json"]["entries"][-1]["text"].endswith("after")


def test_a_first_read_answers_with_the_last_10_messages_and_more_true(probe):
    got = value(probe, "many_session")
    assert got["status"] == 200, got
    data = got["json"]
    assert [e["text"] for e in data["entries"]] == ["m%d" % i for i in range(92, 102)]
    assert data["more"] is True and data["omitted"] is True and data["mark"] == 101 and data["reset"] is False


def test_messages_in_the_query_gives_that_many_with_the_same_mark(probe):
    got = value(probe, "many_session_30")
    assert got["status"] == 200, got
    data = got["json"]
    assert [e["text"] for e in data["entries"]] == ["m%d" % i for i in range(72, 102)]
    assert data["more"] is True and data["omitted"] is True and data["mark"] == 101


def test_messages_100_of_101_answers_with_the_last_100_omitted_and_no_more(probe):
    got = value(probe, "many_session_100")
    assert got["status"] == 200, got
    data = got["json"]
    assert [e["text"] for e in data["entries"]] == ["m%d" % i for i in range(2, 102)]
    assert data["omitted"] is True and data["more"] is False and data["mark"] == 101 and data["reset"] is False


def test_a_read_from_the_mark_says_omitted_and_more_false(probe):
    got = value(probe, "many_session_from_the_mark")
    assert got["status"] == 200, got
    assert got["json"]["entries"] == []
    assert got["json"]["omitted"] is False and got["json"]["more"] is False


def test_a_reset_returns_as_many_messages_as_asked_for(probe):
    got = value(probe, "many_session_reset_3")
    assert got["status"] == 200, got
    data = got["json"]
    assert data["reset"] is True and data["more"] is True
    assert [e["text"] for e in data["entries"]] == ["m99", "m100", "m101"]


def test_messages_outside_1_to_100_is_422_and_no_ssh_runs(probe):
    for messages, got in value(probe, "bad_messages").items():
        assert got["status"] == 422, (messages, got)
        assert got["ssh"] == [], (messages, got["ssh"])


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
    assert [e["line"] for e in got["json"]["entries"]] == [2, 3, 4, 5, 6, 8, 9]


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

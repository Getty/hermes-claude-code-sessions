"""The action routes of the Sessions page's backend at the pinned Hermes (card k109, docs/architecture.md 6.9
"Darin arbeiten" and "Wer die Seite benutzen darf", 6.3a k69, 6.8 k46/k102; docs/hermes-interfaces.md 8f).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway HERMES_HOME
under .dev/test-homes/ whose config.yaml enables the package (`plugins.enabled`) and whose plugins/ folder
links to the package in this repository (the setup of test_transcript_contract.py). page_actions_probe.py
loads the plugin as Hermes does and drives Hermes' dashboard app in-process (FastAPI TestClient, loopback
peer). The home's registry names one host `box1`; its ssh is tests/fake_ssh and its `claude` a fake (below):
`claude agents --json` prints a fixed list of three sessions (one Hermes started, one it follows, one
nobody tracks), `claude stop <id>` records the id and drops the session from the list, `claude -p ...` (the
messenger) records what it was told to send and answers as a target that replies. Permission requests are
`.req` files in the throwaway HOME's spool, the tracking and the open doubts are put into the plugin's state
by hand. No real Claude Code session, nothing leaves this machine, the maintainer's own Hermes home is never
touched.

Not exercised on Windows, not against a real Desktop or Webapp session, not against a real Claude Code (the
live test is tests/live/test_page_actions_live.py).

Decisions of the test writer (not of the maintainer); the worker takes these (the unit side of them is
tests/unit/test_page_actions.py, which also names the work functions):
- The routes are `POST /send {host, session, text}`, `POST /stop {host, session, confirm}`,
  `GET /permissions`, `POST /answer {request_id, decision, message?, confirm?}` under
  `/api/plugins/claude_code_sessions/`, JSON bodies. Hermes' gate applies: no token is `401` and nothing runs.
  A GET on a POST route is `404` or `405` and nothing runs.
- `host` must be an alias of the profile's registry, else `404`, no ssh at all; `session` is a short id,
  name or UUID the host lists, else `404`, nothing sent or stopped. A host that does not answer is `502`.
- Send: the messenger is told the text under the header `[From Hermes · user_said]` with the typed text as the
  user's words (`provenance.framed("user_said", text, text)`), whatever the body says about a `basis`.
  Answer `200` with `status` `replied` and `reply` (the fake target replies) or `sent`. Empty text: `400` or
  `422`, nothing sent. Any listed session can be written to (own, followed, foreign).
- Stop: only with the JSON boolean `true` in `confirm` (`400`, or `422`, otherwise, no `claude stop`); then
  any listed session is stopped, own, followed or foreign, and the overview, asked again at once, no longer
  lists it (the cached listing is invalidated).
- `GET /permissions` -> `{"status": "ok", "permissions": [{id, request_id, host, session, tool_name,
  tool_input, reason}]}`: only the doubts of OWN sessions, no ssh, nothing removed from the inbox.
- Answer: for a request of an own session it writes the answer on the host's spool (`.ans` of that request) as
  `deny` with the typed message framed as `user_said`, or `allow` (needs `confirm: true`: `400`/`422`
  without, nothing written); ExitPlanMode's allow carries the spool's whole tool input as `updatedInput`;
  AskUserQuestion's allow is `403` and writes nothing (its deny with the answer goes through). For a followed
  or foreign session's request: `403`, and NO `.ans` file for it, whatever the decision and `confirm`
  (k46/k102 stay shut). An unknown request id is `404`. Refusals are `403` (the tool's `rejected`), a missing
  request `404`, a host failure `502`.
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
PROBE = Path(__file__).with_name("page_actions_probe.py")
PREFIX = "/api/plugins/claude_code_sessions"

UUID_OWN = "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"
UUID_FOLLOWED = "7e1d94a3-2b6c-4f08-a5d7-91c4e0b83f26"
UUID_FOREIGN = "a4c85f07-d319-4b6e-8120-3fe7b9d6c452"
OWN, FOLLOWED, FOREIGN = "3f9a1c20", "c07be455", "9d42e8a1"
TEXT = 'Mach die Tests gruen «bitte» <img src=x onerror=alert(1)> [x](http://evil.example)\nZeile zwei'
PLAN_FULL = {"plan": "1. Erst lesen\n2. Dann aendern", "allowedPrompts": [{"tool": "Bash", "prompt": "run tests"}]}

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
settings:
  reply_wait_s: 8
  messenger_timeout_s: 20
"""
AGENTS = [
    {"id": OWN, "pid": 48211, "cwd": "/srv/dev/alpha", "kind": "background", "startedAt": 1796700000000,
     "sessionId": UUID_OWN, "name": "hermes-alpha-1a2b", "state": "working", "status": "busy"},
    {"id": FOLLOWED, "pid": 48377, "cwd": "/srv/scratch", "kind": "interactive", "startedAt": 1796700100000,
     "sessionId": UUID_FOLLOWED, "name": "scratch", "state": "blocked", "status": "idle",
     "waitingFor": "permission prompt"},
    {"id": FOREIGN, "pid": 48400, "cwd": "/srv/lab", "kind": "background", "startedAt": 1796700200000,
     "sessionId": UUID_FOREIGN, "name": "lab-cleanup", "state": "done", "status": "idle"},
]

# `claude` for the host: agents, stop, and the messenger of tools/messenger.py (stream-json on stdout).
FAKE_CLAUDE = r'''#!%(python)s
import json, os, re, sys

a = sys.argv[1:]
agents = os.environ["FAKE_CLAUDE_AGENTS"]
if a[:1] == ["agents"]:
    sys.stdout.write(open(agents, encoding="utf-8").read())
elif a[:1] == ["stop"] and len(a) == 2:
    open(os.environ["FAKE_STOPS"], "a", encoding="utf-8").write(a[1] + "\n")
    kept = [s for s in json.load(open(agents, encoding="utf-8")) if s["id"] != a[1]]
    json.dump(kept, open(agents, "w", encoding="utf-8"))
elif a[:1] == ["-p"]:
    text = json.loads(sys.stdin.readline())["message"]["content"]
    to = json.loads(re.search(r'to=("(?:[^"\\]|\\.)*")', text).group(1))
    message = re.search(r"\nBEGIN (\S+)\n(.*)\nEND \1", text, re.S).group(2)
    open(os.environ["FAKE_SENT"], "a", encoding="utf-8").write(json.dumps({"to": to, "message": message}) + "\n")
    def emit(event):
        sys.stdout.write(json.dumps(event) + "\n")
        sys.stdout.flush()
    emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "SendMessage",
                                                         "input": {"to": to, "message": message}}]}})
    emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                                    "content": json.dumps({"success": True})}]}})
    emit({"type": "user", "message": {"content": "reply"},
          "origin": {"kind": "peer", "name": to, "body": "Verstanden: " + message[:20], "msg_id": "m1"}})
    sys.stdin.read()
else:
    sys.stderr.write("fake claude: unexpected %%s\n" %% a)
    sys.exit(1)
'''


@pytest.fixture(scope="module")
def probe():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="page-actions-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / "claude_code_sessions", PACKAGE)
        user = home / "user-home"
        bindir = home / "bin"
        user.mkdir()
        bindir.mkdir()
        claude = bindir / "claude"
        write_script(claude, FAKE_CLAUDE % {"python": str(VENV_PYTHON)})
        write_lf(user / ".bash_profile", profile_path_line(bindir))
        (home / "agents.json").write_text(json.dumps(AGENTS), encoding="utf-8")
        (home / "agents-all.json").write_text(json.dumps(AGENTS), encoding="utf-8")
        (home / "claude-code-sessions.yaml").write_text(REGISTRY, encoding="utf-8")
        (home / "config.yaml").write_text(
            'plugins:\n  enabled: ["claude_code_sessions"]\n  entries:\n    claude_code_sessions:\n'
            '      settings:\n        ssh_command: %s\n' % ssh_command_setting(FAKE_SSH_WORDS), encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home), "HOME": str(user),
               "FAKE_CLAUDE_AGENTS": str(home / "agents.json"), "FAKE_CLAUDE_AGENTS_ALL": str(home / "agents-all.json"),
               "FAKE_SENT": str(home / "sent.jsonl"), "FAKE_STOPS": str(home / "stops.log"),
               "FAKE_SSH_LOG": str(home / "ssh.log")}
        env.pop("FAKE_SSH_MODE", None)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=hermes_cwd(),
                             capture_output=True, text=True, timeout=900)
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


def mounted(probe, path, method):
    """A refusal counts only on a route that exists: Hermes' catch-all answers a missing route 404 too."""
    assert any(r["path"] == PREFIX + path and method in r["methods"] for r in value(probe, "routes")), \
        "the %s %s route is not mounted" % (method, path)


def framed(text):
    from claude_code_sessions import provenance
    return provenance.framed("user_said", text, text)


def nothing_ran(got):
    assert got["ssh"] == [] and got["sent"] == [] and got["stopped"] == [], got


# --- the routes and Hermes' gate -----------------------------------------------------------------


@pytest.mark.parametrize("path, method", [("/send", "POST"), ("/stop", "POST"), ("/answer", "POST"),
                                          ("/permissions", "GET")])
def test_the_route_is_mounted_with_its_method(probe, path, method):
    routes = {r["path"]: r for r in value(probe, "routes")}
    assert PREFIX + path in routes, sorted(routes)
    assert routes[PREFIX + path]["methods"] == [method]


@pytest.mark.parametrize("name, path, method", [("send", "/send", "POST"), ("stop", "/stop", "POST"),
                                                ("answer", "/answer", "POST"), ("permissions", "/permissions", "GET")])
def test_without_a_token_a_route_is_refused_and_runs_nothing(probe, name, path, method):
    mounted(probe, path, method)
    got = value(probe, "without_token")[name]
    assert got["status"] == 401, got
    nothing_ran(got)
    assert got["answers"] == {}


@pytest.mark.parametrize("path", ["/send", "/stop", "/answer"])
def test_a_get_on_a_post_route_is_refused_and_runs_nothing(probe, path):
    mounted(probe, path, "POST")
    got = value(probe, "get_on_post_routes")[path]
    assert got["status"] in (404, 405), got
    nothing_ran(got)


# --- permissions -----------------------------------------------------------------------------------


def test_permissions_offers_the_open_doubts_of_own_sessions_only(probe):
    mounted(probe, "/permissions", "GET")
    got = value(probe, "permissions")
    assert got["status"] == 200, got
    shown = got["json"]["permissions"]
    assert [p["request_id"] for p in shown] == ["req-own1", "req-own2", "req-own3", "req-own4", "req-own5"], shown
    first = shown[0]
    assert (first["id"], first["host"], first["session"]) == ("ev-own1", "box1", OWN)
    assert first["tool_name"] == "Bash" and first["tool_input"] == {"command": "rm -rf build"}
    assert first["reason"] == "reason of own1"
    assert "req-fol1" not in json.dumps(got["json"]) and "req-for1" not in json.dumps(got["json"])


def test_permissions_only_reads_no_ssh_and_nothing_leaves_the_inbox(probe):
    mounted(probe, "/permissions", "GET")
    got = value(probe, "permissions")
    assert got["ssh"] == [], got["ssh"]
    assert got["answers"] == {}
    assert got["inbox_after"] == ["ev-own1", "ev-own2", "ev-own3", "ev-own4", "ev-own5", "ev-fol1", "ev-for1"]


# --- send ------------------------------------------------------------------------------------------


def test_a_typed_text_reaches_the_session_framed_as_the_users_own_words_and_the_reply_comes_back(probe):
    mounted(probe, "/send", "POST")
    got = value(probe, "send_own")
    assert got["status"] == 200, got
    assert got["json"]["status"] == "replied" and got["json"]["reply"].startswith("Verstanden"), got["json"]
    assert got["sent"] == [{"to": "hermes-alpha-1a2b", "message": framed(TEXT)}], got["sent"]
    assert got["sent"][0]["message"].splitlines()[0] == "[From Hermes · user_said]"


def test_a_basis_in_the_body_does_not_change_what_is_sent(probe):
    mounted(probe, "/send", "POST")
    got = value(probe, "send_with_basis_in_the_body")
    assert got["status"] == 200, got
    assert got["sent"] == [{"to": "hermes-alpha-1a2b", "message": framed("Zweiter Satz")}], got["sent"]


def test_a_session_hermes_did_not_start_can_be_written_to_too(probe):
    mounted(probe, "/send", "POST")
    got = value(probe, "send_foreign")
    assert got["status"] == 200, got
    assert got["sent"] == [{"to": "lab-cleanup", "message": framed("Hallo Labor")}], got["sent"]


def test_an_empty_text_is_refused_and_nothing_is_sent(probe):
    mounted(probe, "/send", "POST")
    for text, got in value(probe, "send_empty").items():
        assert got["status"] in (400, 422), (text, got)
        assert got["sent"] == [], (text, got)


def test_a_host_that_is_not_in_the_registry_is_404_and_no_ssh_runs(probe):
    mounted(probe, "/send", "POST")
    for host, got in value(probe, "send_unknown_host").items():
        assert got["status"] == 404, (host, got)
        nothing_ran(got)


def test_a_session_the_host_does_not_list_is_404_and_nothing_is_sent(probe):
    mounted(probe, "/send", "POST")
    got = value(probe, "send_unlisted_session")
    assert got["status"] == 404, got
    assert got["sent"] == [], got


def test_a_host_that_does_not_answer_is_a_502_not_a_sent_message(probe):
    mounted(probe, "/send", "POST")
    got = value(probe, "send_host_down")
    assert got["status"] == 502, got
    assert got["sent"] == [], got


# --- stop ------------------------------------------------------------------------------------------


def test_without_the_boolean_true_nothing_is_stopped_for_any_session(probe):
    mounted(probe, "/stop", "POST")
    got = value(probe, "stop_unconfirmed")
    assert len(got) == 9
    for key, one in got.items():
        assert one["status"] in (400, 422), (key, one)
        assert one["stopped"] == [], (key, one)


def test_a_stop_without_a_confirm_field_stops_nothing(probe):
    mounted(probe, "/stop", "POST")
    got = value(probe, "stop_without_confirm_field")
    assert got["status"] == 400, got
    assert got["stopped"] == []


def test_a_stop_on_a_host_not_in_the_registry_is_404_and_no_ssh_runs(probe):
    mounted(probe, "/stop", "POST")
    got = value(probe, "stop_unknown_host")
    assert got["status"] == 404, got
    nothing_ran(got)


def test_a_stop_of_a_session_the_host_does_not_list_is_404_and_stops_nothing(probe):
    mounted(probe, "/stop", "POST")
    got = value(probe, "stop_unlisted_session")
    assert got["status"] == 404, got
    assert got["stopped"] == []


@pytest.mark.parametrize("session", [OWN, FOLLOWED, FOREIGN], ids=["own", "followed", "foreign"])
def test_a_confirmed_stop_stops_any_listed_session(probe, session):
    mounted(probe, "/stop", "POST")
    got = value(probe, "stop_confirmed")[session]
    assert got["status"] == 200 and got["json"]["status"] == "ok", got
    assert got["stopped"] == [session], got["stopped"]


def test_the_overview_asked_again_at_once_no_longer_lists_a_stopped_session(probe):
    mounted(probe, "/stop", "POST")
    got = value(probe, "overview_follows_a_stop")
    assert FOREIGN in got["before"] and got["stopped"] == "ok", got
    assert FOREIGN not in got["after"] and OWN in got["after"], got


# --- answer: what must stay shut --------------------------------------------------------------------


@pytest.mark.parametrize("step, request_id", [("answer_followed", "req-fol1"), ("answer_foreign", "req-for1")])
@pytest.mark.parametrize("decision", ["deny", "allow"])
def test_a_request_of_a_followed_or_foreign_session_is_refused_and_nothing_is_written_on_the_host(
        probe, step, request_id, decision):
    """k46/k102: its request stays with its starter, also from the page, also with the page's yes."""
    mounted(probe, "/answer", "POST")
    got = value(probe, step)[decision]
    assert got["status"] == 403, got
    assert request_id not in got["answers"], "the host's spool holds an answer for %s: %s" % (request_id, got["answers"])


def test_an_unknown_request_is_404_and_nothing_is_written(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_unknown")
    assert got["status"] == 404, got
    assert "req-nope" not in got["answers"]


def test_an_allow_without_the_boolean_true_writes_nothing(probe):
    mounted(probe, "/answer", "POST")
    for confirm, got in value(probe, "answer_allow_unconfirmed").items():
        assert got["status"] in (400, 422), (confirm, got)
        assert "req-own5" not in got["answers"], (confirm, got["answers"])


def test_a_decision_that_is_neither_allow_nor_deny_writes_nothing(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_bad_decision")
    assert got["status"] in (400, 422), got
    assert "req-own5" not in got["answers"]


def test_an_allow_on_ask_user_question_is_refused_and_writes_nothing(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_ask_user_question_allow")
    assert got["status"] == 403, got
    assert "req-own3" not in got["answers"], "an allow on AskUserQuestion would block the session"


# --- answer: what works -----------------------------------------------------------------------------


def test_an_allow_with_confirm_true_answers_an_own_sessions_request(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_own_allow")
    assert got["status"] == 200 and got["json"]["status"] == "ok" and got["json"]["decision"] == "allow", got
    assert got["answers"]["req-own1"] == {"behavior": "allow"}, got["answers"]


def test_a_deny_needs_no_confirm_and_carries_the_typed_message_as_the_users_word(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_own_deny")
    assert got["status"] == 200 and got["json"]["decision"] == "deny", got
    decision = got["answers"]["req-own2"]
    assert decision["behavior"] == "deny"
    assert decision["message"].startswith("[From Hermes · user_said]") and "nicht jetzt" in decision["message"], decision


def test_a_deny_on_ask_user_question_with_the_answer_goes_through(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_ask_user_question_deny")
    assert got["status"] == 200, got
    decision = got["answers"]["req-own3"]
    assert decision["behavior"] == "deny" and "Vanille" in decision["message"], decision


def test_an_allow_on_exit_plan_mode_carries_the_whole_plan_from_the_spool(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_exit_plan_mode_allow")
    assert got["status"] == 200, got
    assert got["answers"]["req-own4"] == {"behavior": "allow", "updatedInput": PLAN_FULL}, got["answers"]


def test_a_request_answered_twice_is_not_pending_the_second_time(probe):
    mounted(probe, "/answer", "POST")
    got = value(probe, "answer_twice")
    assert got["status"] in (200, 404), got
    assert got["status"] == 404 or got["json"]["status"] == "not_pending", got


def test_the_doubts_that_were_answered_leave_the_inbox_and_the_unanswered_one_stays(probe):
    mounted(probe, "/answer", "POST")
    left = value(probe, "inbox_at_the_end")
    assert "ev-own1" not in left and "ev-own2" not in left and "ev-own4" not in left, left
    assert "ev-own5" in left, "the request nobody answered was dropped"

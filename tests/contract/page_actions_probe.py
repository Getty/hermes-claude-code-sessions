"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME and HOME; driven by
test_page_actions_contract.py. Writes one JSON object to the file named by argv[1]. Not a test module.

Loads the plugin as Hermes does and drives the dashboard app of `hermes_cli.web_server` in-process (FastAPI
TestClient, loopback peer) through the action routes of `/api/plugins/claude-code-sessions/`: `POST /send`,
`POST /stop`, `GET /permissions`, `POST /answer`. The home's registry names one host; its `ssh` is
tests/fake_ssh and its `claude` a fake (written by the test): `agents --json` prints a fixed list, `stop`
records the id and drops it from the list, `-p ...` (the messenger) records what it was told to send and
answers like a target that replies. Permission requests are `.req` files in the throwaway HOME's spool; the
tracked and followed sessions and the open doubts are put into the plugin's state by hand. For every request
the probe records the answer, the ssh calls, what the fake claude was asked to send or stop, and the `.ans`
files that exist. No real Claude Code session, nothing leaves this machine.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID, ROUTE_PREFIX  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), "refusing to run against %s" % home

PREFIX = ROUTE_PREFIX
SSH_LOG = Path(os.environ["FAKE_SSH_LOG"])
SENT = Path(os.environ["FAKE_SENT"])
STOPS = Path(os.environ["FAKE_STOPS"])
SPOOL = Path(os.environ["HOME"]) / ".local" / "state" / "hermes-claude-code-sessions" / "spool"
out: dict = {}

OWN, FOLLOWED, FOREIGN = "3f9a1c20", "c07be455", "9d42e8a1"
TEXT = 'Mach die Tests gruen «bitte» <img src=x onerror=alert(1)> [x](http://evil.example)\nZeile zwei'
PLAN_FULL = {"plan": "1. Erst lesen\n2. Dann aendern", "allowedPrompts": [{"tool": "Bash", "prompt": "run tests"}]}


def check(name):
    def wrap(fn):
        try:
            out[name] = {"value": fn()}
        except BaseException as exc:  # noqa: BLE001 - every failure is a result here
            out[name] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        return fn
    return wrap


def within(seconds, fn):
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = "%s: %s" % (type(exc).__name__, exc)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError("no answer within %s s" % seconds)
    if "error" in box:
        raise RuntimeError(box["error"])
    return box["value"]


from hermes_cli.plugins import get_plugin_manager  # noqa: E402

manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out["loaded"] = loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None)

from fastapi.testclient import TestClient  # noqa: E402
from hermes_cli import web_server as ws_mod  # noqa: E402
from hermes_cli.plugins_state import PluginState  # noqa: E402

ws_mod.app.state.bound_host = "127.0.0.1"
client = TestClient(ws_mod.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
AUTH = {"X-Hermes-Session-Token": ws_mod._SESSION_TOKEN}
state = PluginState(PLUGIN_ID)


def lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def answers() -> dict:
    """request id -> the decision written for it (the `.ans` files), only for those that exist."""
    found = {}
    for f in sorted(SPOOL.glob("*.ans")):
        found[f.stem] = json.loads(f.read_text(encoding="utf-8"))["hookSpecificOutput"]["decision"]
    return found


def event(n, session, tool, tool_input, request=None):
    return {"id": "ev-" + n, "kind": "doubt", "host": "box1", "session": session, "at": "2026-12-20T10:00:00+00:00",
            "text": "Session %s asks for permission: tool %s" % (session, tool), "request_id": request or "req-" + n,
            "tool_name": tool, "tool_input": tool_input, "reason": "reason of " + n}


EVENTS = [
    event("own1", OWN, "Bash", {"command": "rm -rf build"}),
    event("own2", OWN, "Write", {"file_path": "/srv/dev/alpha/x.txt"}),
    event("own3", OWN, "AskUserQuestion", {"questions": [{"question": "Welche Sorte?"}]}),
    event("own4", OWN, "ExitPlanMode", {"plan": "1. Erst lesen"}),
    event("own5", OWN, "Bash", {"command": "make deploy"}),
    event("fol1", FOLLOWED, "Bash", {"command": "echo followed"}),
    event("for1", FOREIGN, "Bash", {"command": "echo foreign"}),
]
SPOOLED = {"req-own1": ("Bash", {"command": "rm -rf build"}), "req-own2": ("Write", {"file_path": "/srv/dev/alpha/x.txt"}),
           "req-own3": ("AskUserQuestion", {"questions": [{"question": "Welche Sorte?"}]}),
           "req-own4": ("ExitPlanMode", PLAN_FULL), "req-own5": ("Bash", {"command": "make deploy"}),
           "req-fol1": ("Bash", {"command": "echo followed"}), "req-for1": ("Bash", {"command": "echo foreign"})}


def seed():
    state.set("watch_sessions", {"box1": {
        OWN: {"entry": {"name": "alpha", "host": "box1", "path": "/srv/dev/alpha", "description": "d"}, "task": "t",
              "origin": "", "session_id": None, "working": True},
        FOLLOWED: {"entry": {"name": "scratch", "host": "box1", "path": "/srv/scratch", "description": ""}, "task": "",
                   "origin": "", "session_id": None, "working": True, "followed": True}}})
    state.set("inbox_events", EVENTS)
    SPOOL.mkdir(parents=True, exist_ok=True)
    for rid, (tool, tool_input) in SPOOLED.items():
        (SPOOL / (rid + ".req")).write_text(json.dumps({"received_at": "2026-12-20T10:00:00Z", "session_id": "s", "cwd": "/",
                                                        "tool_name": tool, "tool_input": tool_input}), encoding="utf-8")


def inbox_ids() -> list[str]:
    return [e["id"] for e in state.get("inbox_events", None) or []]


def ask(method, path, body=None, *, headers=AUTH, mode=None):
    """One request: status, the JSON (or the text), the ssh calls, the fake claude's sends and stops it
    caused, and the `.ans` files that exist afterwards."""
    ssh0, sent0, stops0 = len(lines(SSH_LOG)), len(lines(SENT)), len(lines(STOPS))
    if mode:
        os.environ["FAKE_SSH_MODE"] = mode
    try:
        r = within(90, lambda: client.request(method, PREFIX + path, json=body, headers=headers))
    finally:
        os.environ.pop("FAKE_SSH_MODE", None)
    try:
        data = r.json()
    except ValueError:
        data = r.text[:500]
    return {"status": r.status_code, "json": data, "ssh": lines(SSH_LOG)[ssh0:],
            "sent": [json.loads(x) for x in lines(SENT)[sent0:]], "stopped": lines(STOPS)[stops0:], "answers": answers()}


@check("routes")
def _routes():
    return sorted([{"path": getattr(r, "path", ""), "methods": sorted(getattr(r, "methods", None) or [])}
                   for r in ws_mod.app.router.routes if getattr(r, "path", "").startswith(PREFIX)],
                  key=lambda r: r["path"])


seed()

# --- the gate -----------------------------------------------------------------------------------


@check("without_token")
def _no_token():
    return {"send": ask("POST", "/send", {"host": "box1", "session": OWN, "text": "hi"}, headers={}),
            "stop": ask("POST", "/stop", {"host": "box1", "session": OWN, "confirm": True}, headers={}),
            "answer": ask("POST", "/answer", {"request_id": "req-own2", "decision": "deny"}, headers={}),
            "permissions": ask("GET", "/permissions", headers={})}


@check("get_on_post_routes")
def _gets():
    return {p: ask("GET", p) for p in ("/send", "/stop", "/answer")}


# --- permissions (read only) -------------------------------------------------------------------


@check("permissions")
def _permissions():
    got = ask("GET", "/permissions")
    got["inbox_after"] = inbox_ids()
    return got


# --- send ---------------------------------------------------------------------------------------


@check("send_own")
def _send_own():
    return ask("POST", "/send", {"host": "box1", "session": OWN, "text": TEXT})


@check("send_with_basis_in_the_body")
def _send_basis():
    return ask("POST", "/send", {"host": "box1", "session": OWN, "text": "Zweiter Satz", "basis": "hermes",
                                 "user_words": "etwas ganz anderes"})


@check("send_foreign")
def _send_foreign():
    return ask("POST", "/send", {"host": "box1", "session": FOREIGN, "text": "Hallo Labor"})


@check("send_empty")
def _send_empty():
    return {t: ask("POST", "/send", {"host": "box1", "session": OWN, "text": t}) for t in ("", "   ", "\n")}


@check("send_unknown_host")
def _send_unknown_host():
    return {h: ask("POST", "/send", {"host": h, "session": OWN, "text": "hi"})
            for h in ("nope", "box1; touch /tmp/hccs-pwned", "-oProxyCommand=touch /tmp/hccs-pwned")}


@check("send_unlisted_session")
def _send_unlisted():
    return ask("POST", "/send", {"host": "box1", "session": "deadbeef", "text": "hi"})


@check("send_host_down")
def _send_down():
    return ask("POST", "/send", {"host": "box1", "session": OWN, "text": "hi"}, mode="refused")


# --- stop ---------------------------------------------------------------------------------------


@check("stop_unconfirmed")
def _stop_unconfirmed():
    return {"%s:%s" % (s, c): ask("POST", "/stop", {"host": "box1", "session": s, "confirm": c})
            for s in (OWN, FOLLOWED, FOREIGN) for c in (False, "true", 1)}


@check("stop_without_confirm_field")
def _stop_no_field():
    return ask("POST", "/stop", {"host": "box1", "session": OWN})


@check("stop_unknown_host")
def _stop_unknown_host():
    return ask("POST", "/stop", {"host": "nope", "session": OWN, "confirm": True})


@check("stop_unlisted_session")
def _stop_unlisted():
    return ask("POST", "/stop", {"host": "box1", "session": "deadbeef", "confirm": True})


# --- answer: what must stay shut ---------------------------------------------------------------


def reopen(event_id):
    """The doubt is open again (a refused answer may remove it from the inbox, as the tool does)."""
    events = state.get("inbox_events", None) or []
    if event_id not in [e["id"] for e in events]:
        state.set("inbox_events", events + [e for e in EVENTS if e["id"] == event_id])


def answer_each(request_id, event_id):
    found = {}
    for d in ("deny", "allow"):
        reopen(event_id)
        found[d] = ask("POST", "/answer", {"request_id": request_id, "decision": d, "confirm": True, "message": "ja"})
    return found


@check("answer_followed")
def _answer_followed():
    return answer_each("req-fol1", "ev-fol1")


@check("answer_foreign")
def _answer_foreign():
    return answer_each("req-for1", "ev-for1")


@check("answer_unknown")
def _answer_unknown():
    return ask("POST", "/answer", {"request_id": "req-nope", "decision": "deny"})


@check("answer_allow_unconfirmed")
def _answer_allow_unconfirmed():
    return {str(c): ask("POST", "/answer", {"request_id": "req-own5", "decision": "allow", "confirm": c})
            for c in (False, "true", 1, None)}


@check("answer_ask_user_question_allow")
def _answer_ask_allow():
    return ask("POST", "/answer", {"request_id": "req-own3", "decision": "allow", "confirm": True})


@check("answer_bad_decision")
def _answer_bad():
    return ask("POST", "/answer", {"request_id": "req-own5", "decision": "maybe", "confirm": True})


# --- answer: what must work ---------------------------------------------------------------------


@check("answer_own_allow")
def _answer_own_allow():
    return ask("POST", "/answer", {"request_id": "req-own1", "decision": "allow", "confirm": True})


@check("answer_own_deny")
def _answer_own_deny():
    return ask("POST", "/answer", {"request_id": "req-own2", "decision": "deny", "message": "nicht jetzt"})


@check("answer_ask_user_question_deny")
def _answer_ask_deny():
    return ask("POST", "/answer", {"request_id": "req-own3", "decision": "deny", "message": "Vanille"})


@check("answer_exit_plan_mode_allow")
def _answer_plan():
    return ask("POST", "/answer", {"request_id": "req-own4", "decision": "allow", "confirm": True})


@check("answer_twice")
def _answer_twice():
    return ask("POST", "/answer", {"request_id": "req-own1", "decision": "allow", "confirm": True})


@check("inbox_at_the_end")
def _inbox_end():
    return inbox_ids()


# --- stop, confirmed, and the overview that must follow it (last: the overview starts a poll) ---


@check("stop_confirmed")
def _stop_confirmed():
    return {s: ask("POST", "/stop", {"host": "box1", "session": s, "confirm": True}) for s in (OWN, FOLLOWED, FOREIGN)}


@check("overview_follows_a_stop")
def _overview_stop():
    # a listing fresh from the cache must not survive a stop: restore two sessions, ask, stop one, ask again
    agents = Path(os.environ["FAKE_CLAUDE_AGENTS"])
    agents.write_text(Path(os.environ["FAKE_CLAUDE_AGENTS_ALL"]).read_text(encoding="utf-8"), encoding="utf-8")
    before = ask("GET", "/overview")
    stopped = ask("POST", "/stop", {"host": "box1", "session": FOREIGN, "confirm": True})
    after = ask("GET", "/overview")
    ids = lambda r: [s["id"] for h in r["json"]["hosts"] for s in h["sessions"]]  # noqa: E731
    return {"before": ids(before), "stopped": stopped["json"]["status"] if isinstance(stopped["json"], dict) else stopped["json"], "after": ids(after)}


Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
sys.stdout.flush()
os._exit(0)

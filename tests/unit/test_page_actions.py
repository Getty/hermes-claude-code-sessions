"""Working in a session from the Sessions page: `POST /send`, `POST /stop`, `GET /permissions`,
`POST /answer` of `claude_code_sessions/dashboard/plugin_api.py` (card k109, docs/architecture.md 6.9
"Darin arbeiten" and "Wer die Seite benutzen darf", 6.3a provenance k69, 6.8 "Freigaben bleiben beim Starter"
k46/k102, 11).

Two layers, no Hermes server, no ssh, no Claude session:
- Part A drives the router in-process (FastAPI + httpx ASGI) with spies in place of the work functions:
  what the HTTP layer decides (method, body shape, `confirm`, refusals, status codes, off the loop, the
  overview invalidated).
- Part B calls the work functions over the real tool code with the fakes of tests/unit/test_tools.py
  (its `env` fixture): what the page's actions do to a session, a messenger and a permission request.
What the routes do behind Hermes' gate with a real registry and ssh is tests/contract/test_page_actions_contract.py.

Decisions of the test writer (not of the maintainer; the worker takes these names and rules):
- The synchronous work sits in four functions of `plugin_api`, called through `asyncio.to_thread` (ssh and
  file reads must not run on the gateway's loop), each over a `tools.Deps` that `plugin_api._deps()` builds
  (the overview's own `deps`, a `PageHost` behind it: it has `registry_path`, `state`, `ssh_command()`, no
  `current_session_key()`, no `spawn()`):
    `_do_send(deps, host, session, text) -> dict`      the tool `claude_sessions send`, basis fixed to
                                                        `user_said`, `user_words` = `message` = `text`
    `_do_stop(deps, host, session) -> dict`            the tool `claude_sessions stop`, whatever the session's
                                                        tracking; the click's dialog is the yes, not k50's gate
    `_do_permissions(deps) -> dict`                    `{"status": "ok", "permissions": [...]}`, read only
    `_do_answer(deps, request_id, decision, message)`  the tool `claude_inbox answer`, basis `user_said`
  They resolve the plugin modules through `plugin_api._package()` (as `_overview()` does), so the tests can
  point that at the package under test. Each returns the tool's result dict.
- Routes: `POST /send {host, session, text}`, `POST /stop {host, session, confirm}`,
  `GET /permissions`, `POST /answer {request_id, decision, message?, confirm?}`; JSON bodies. A GET on a POST
  route is `405`.
- Body rules: a missing or non-string field is `422`; `text` that is empty or only blanks is refused
  (`400` or `422`) before anything runs; the text is passed on verbatim (no strip: it is the user's
  literal words). A `basis` or `user_words` in a body is IGNORED: the work function has no parameter for
  them, so nothing but `user_said` can be sent from the page. `confirm` counts only as the JSON boolean
  `true` (not `"true"`, `1`, `"yes"`): without it `/stop` and an `allow` on `/answer` are `400` (a
  `confirm` that is no boolean may also be `422`) and run nothing. `deny` needs no `confirm`.
  `decision` is `allow` or `deny`, else `400` or `422`.
- The tool's result `status` maps to HTTP: `not_found` -> 404, `rejected` -> 403, `error` -> 502, anything
  else (`ok`, `sent`, `replied`, `not_sent`, `not_pending`, ...) -> 200 with the result as the body.
- After send, stop and answer the overview is invalidated (the tools do the same, `_CHANGES_LISTING`), also
  when the result was an error; not after `GET /permissions` and not after a refused request.
- A page send adopts no messenger (`watcher.adopt` / `watcher.ensure` need a conversation to report to and a
  `spawn`, a page has neither): when no reply came within the wait the answer is `sent` and the messenger is
  closed; the reply is then read in the transcript.
- `GET /permissions` lists the open doubts (`kind == "doubt"`) of OWN sessions (`watcher.tracking == "own"`)
  only, each as `{id, request_id, host, session, tool_name, tool_input, reason}` (`tool_input` as data), and
  changes nothing (the inbox keeps every event, also the followed and foreign ones).
"""
from __future__ import annotations

import asyncio
import copy
import importlib
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
from fastapi import FastAPI  # noqa: E402

import claude_code_sessions  # noqa: E402
from claude_code_sessions import judge, provenance, watcher  # noqa: E402
from claude_code_sessions.dashboard import plugin_api  # noqa: E402
from claude_code_sessions.messenger import Delivery, Reply  # noqa: E402

# Part B reuses the fakes of test_tools (pytest puts tests/unit on sys.path; the module is the one collected).
from test_tools import (ASK_DOUBT, DOUBT, FINISHED, PLAN_DOUBT, PLAN_FULL, S_A, S_ASKING, S_B, S_OUT,  # noqa: E402,F401
                        env, followed_record, spool_request, track_record)


@pytest.fixture(autouse=True)
def the_package_under_test(monkeypatch):
    """`plugin_api._package()` would import a second copy of the package under a private name; the work
    functions then would not see the fakes of Part B."""
    monkeypatch.setattr(plugin_api, "_package", lambda: claude_code_sessions)


# =================================================================================================
# Part A: the routes
# =================================================================================================

DEPS = SimpleNamespace(registry_path=None)   # `registry_path` is set by the `spies` fixture
OK = {"status": "ok"}
ROUTES = {"/send": "POST", "/stop": "POST", "/answer": "POST", "/permissions": "GET"}
SEND = {"host": "box1", "session": "3f9a1c20", "text": "Mach die Tests gruen"}
STOP = {"host": "box1", "session": "3f9a1c20", "confirm": True}
DENY = {"request_id": "req-7", "decision": "deny"}
ALLOW = {"request_id": "req-7", "decision": "allow", "confirm": True}


def app():
    found = FastAPI()
    found.include_router(plugin_api.router)
    return found


def call(method, path, body=None):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app()), base_url="http://test") as client:
            return await client.request(method, path, json=body)

    return asyncio.run(run())


class Spies:
    def __init__(self):
        self.calls = []        # (name, args after deps)
        self.deps_seen = []
        self.results = {}      # name -> the dict the fake returns
        self.invalidated = 0

    def names(self):
        return [n for n, _a in self.calls]


@pytest.fixture
def spies(monkeypatch, tmp_path):
    s = Spies()
    DEPS.registry_path = tmp_path / "claude-code-sessions.yaml"
    monkeypatch.setattr(plugin_api, "_deps", lambda: DEPS, raising=False)

    def fake(name):
        def f(deps, *args):
            s.deps_seen.append(deps)
            s.calls.append((name, args))
            return s.results.get(name, OK)
        return f

    for name in ("send", "stop", "answer", "permissions"):
        monkeypatch.setattr(plugin_api, "_do_" + name, fake(name), raising=False)
    overview = importlib.import_module("claude_code_sessions.overview")

    def invalidate(self):
        s.invalidated += 1

    monkeypatch.setattr(overview.Overview, "invalidate", invalidate)
    return s


def test_the_router_has_the_four_routes_with_their_methods():
    routes = {r.path: r for r in plugin_api.router.routes}
    for path, method in ROUTES.items():
        assert path in routes, sorted(routes)
        assert routes[path].methods == {method}, (path, routes[path].methods)


@pytest.mark.parametrize("path", ["/send", "/stop", "/answer"])
def test_a_get_on_an_action_route_is_405_and_runs_nothing(spies, path):
    got = call("GET", path)

    assert got.status_code == 405, got.text
    assert spies.calls == [] and spies.invalidated == 0


def test_a_post_on_the_permissions_route_is_405(spies):
    got = call("POST", "/permissions", {})

    assert got.status_code == 405
    assert spies.calls == []


# --- send ----------------------------------------------------------------------------------------


def test_send_hands_host_session_and_text_to_the_work_function_and_answers_with_its_result(spies):
    spies.results["send"] = {"status": "replied", "host": "box1", "id": "3f9a1c20", "reply": "Gruen."}

    got = call("POST", "/send", SEND)

    assert got.status_code == 200 and got.json() == spies.results["send"]
    assert spies.calls == [("send", ("box1", "3f9a1c20", "Mach die Tests gruen"))]
    assert spies.deps_seen == [DEPS]


def test_send_passes_the_text_verbatim(spies):
    text = "  Zeile eins\n\n«zwei» <b>x</b> [l](http://e.example)  \n"

    call("POST", "/send", {**SEND, "text": text})

    assert spies.calls == [("send", ("box1", "3f9a1c20", text))]


def test_a_basis_or_user_words_in_the_body_change_nothing(spies):
    got = call("POST", "/send", {**SEND, "basis": "hermes", "user_words": "etwas anderes", "message": "x"})

    assert got.status_code == 200, got.text
    assert spies.calls == [("send", ("box1", "3f9a1c20", "Mach die Tests gruen"))], \
        "the work function must get no way to choose another basis or other words"


@pytest.mark.parametrize("text", ["", " ", "\n\t  \n"])
def test_send_without_words_is_refused_and_runs_nothing(spies, text):
    got = call("POST", "/send", {**SEND, "text": text})

    assert got.status_code in (400, 422), got.text
    assert spies.calls == [] and spies.invalidated == 0


@pytest.mark.parametrize("body", [
    {"session": "3f9a1c20", "text": "x"}, {"host": "box1", "text": "x"}, {"host": "box1", "session": "3f9a1c20"},
    {"host": 7, "session": "3f9a1c20", "text": "x"}, {"host": "box1", "session": ["a"], "text": "x"},
    {"host": "box1", "session": "3f9a1c20", "text": {"a": 1}}, {},
])
def test_send_with_a_missing_or_non_text_field_is_422_and_runs_nothing(spies, body):
    got = call("POST", "/send", body)

    assert got.status_code == 422, got.text
    assert spies.calls == []


# --- stop ----------------------------------------------------------------------------------------


def test_stop_with_confirm_true_runs_it(spies):
    got = call("POST", "/stop", STOP)

    assert got.status_code == 200 and got.json() == OK
    assert spies.calls == [("stop", ("box1", "3f9a1c20"))]
    assert spies.deps_seen == [DEPS]


@pytest.mark.parametrize("confirm", [False, None, "true", "yes", 1, "True", [True], {"x": 1}, 0, ""])
def test_stop_without_the_boolean_true_is_refused_and_runs_nothing(spies, confirm):
    got = call("POST", "/stop", {**STOP, "confirm": confirm})

    assert got.status_code in (400, 422), got.text
    assert spies.calls == [] and spies.invalidated == 0


def test_stop_without_a_confirm_field_is_400_and_runs_nothing(spies):
    got = call("POST", "/stop", {"host": "box1", "session": "3f9a1c20"})

    assert got.status_code == 400, got.text
    assert spies.calls == []


@pytest.mark.parametrize("body", [{"session": "3f9a1c20", "confirm": True}, {"host": "box1", "confirm": True},
                                  {"host": 1, "session": "3f9a1c20", "confirm": True}, {}])
def test_stop_with_a_missing_or_non_text_field_is_422_and_runs_nothing(spies, body):
    got = call("POST", "/stop", body)

    assert got.status_code == 422, got.text
    assert spies.calls == []


# --- permissions ---------------------------------------------------------------------------------


def test_permissions_answers_with_the_read(spies):
    spies.results["permissions"] = {"status": "ok", "permissions": [{"request_id": "req-7"}]}

    got = call("GET", "/permissions")

    assert got.status_code == 200 and got.json() == spies.results["permissions"]
    assert spies.calls == [("permissions", ())]
    assert spies.invalidated == 0, "reading the open requests changes nothing on a host"


# --- answer --------------------------------------------------------------------------------------


def test_deny_needs_no_confirm_and_passes_the_request_decision_and_message(spies):
    got = call("POST", "/answer", {**DENY, "message": "nicht im Build-Ordner"})

    assert got.status_code == 200 and got.json() == OK
    assert spies.calls == [("answer", ("req-7", "deny", "nicht im Build-Ordner"))]
    assert spies.deps_seen == [DEPS]


def test_deny_without_a_message_passes_none(spies):
    call("POST", "/answer", DENY)

    assert spies.calls == [("answer", ("req-7", "deny", None))]


def test_allow_with_confirm_true_runs_it(spies):
    got = call("POST", "/answer", ALLOW)

    assert got.status_code == 200
    assert spies.calls == [("answer", ("req-7", "allow", None))]


def test_a_basis_in_the_answer_body_changes_nothing(spies):
    call("POST", "/answer", {**DENY, "basis": "hermes", "user_words": "x"})

    assert spies.calls == [("answer", ("req-7", "deny", None))]


@pytest.mark.parametrize("confirm", [False, None, "true", "yes", 1, [True], 0])
def test_allow_without_the_boolean_true_is_refused_and_runs_nothing(spies, confirm):
    got = call("POST", "/answer", {**ALLOW, "confirm": confirm})

    assert got.status_code in (400, 422), got.text
    assert spies.calls == [] and spies.invalidated == 0


def test_allow_without_a_confirm_field_is_400_and_runs_nothing(spies):
    got = call("POST", "/answer", {"request_id": "req-7", "decision": "allow"})

    assert got.status_code == 400, got.text
    assert spies.calls == []


@pytest.mark.parametrize("decision", ["maybe", "ALLOW", "", None, True, 1, "allow "])
def test_a_decision_other_than_allow_or_deny_is_refused_and_runs_nothing(spies, decision):
    got = call("POST", "/answer", {"request_id": "req-7", "decision": decision, "confirm": True})

    assert got.status_code in (400, 422), got.text
    assert spies.calls == []


@pytest.mark.parametrize("body", [
    {"decision": "deny"}, {"request_id": 7, "decision": "deny"}, {"request_id": "", "decision": "deny"},
    {"request_id": "req-7", "decision": "deny", "message": 5}, {"request_id": ["a"], "decision": "deny"},
])
def test_an_answer_with_a_missing_or_non_text_field_is_refused_and_runs_nothing(spies, body):
    got = call("POST", "/answer", body)

    assert got.status_code in (400, 422), got.text
    assert spies.calls == []


# --- results as HTTP -----------------------------------------------------------------------------

ACTIONS = [("/send", SEND, "send"), ("/stop", STOP, "stop"), ("/answer", ALLOW, "answer")]


@pytest.mark.parametrize("path, body, name", ACTIONS)
@pytest.mark.parametrize("status, http", [("not_found", 404), ("rejected", 403), ("error", 502)])
def test_a_failed_result_is_an_http_error_with_the_text_in_the_body(spies, path, body, name, status, http):
    spies.results[name] = {"status": status, "error": "Sitzung nicht da <b>x</b>"}

    got = call("POST", path, body)

    assert got.status_code == http, got.text
    assert "Sitzung nicht da <b>x</b>" in got.text


@pytest.mark.parametrize("path, body, name", ACTIONS)
@pytest.mark.parametrize("status", ["ok", "sent", "replied", "not_sent", "not_pending"])
def test_a_result_that_is_no_failure_is_200_with_the_result(spies, path, body, name, status):
    spies.results[name] = {"status": status, "note": "n"}

    got = call("POST", path, body)

    assert got.status_code == 200 and got.json() == {"status": status, "note": "n"}


def test_not_sent_is_200_with_status_not_sent_and_the_reason_so_the_page_can_tell_it_from_success(spies):
    spies.results["send"] = {"status": "not_sent", "error": "Senden nicht bestaetigt"}

    got = call("POST", "/send", SEND)

    assert got.status_code == 200, got.text
    assert got.json()["status"] == "not_sent" and got.json()["error"] == "Senden nicht bestaetigt"


@pytest.mark.parametrize("path, body, name", ACTIONS)
@pytest.mark.parametrize("status", ["ok", "error", "rejected"])
def test_the_overview_is_invalidated_after_every_action_that_ran(spies, path, body, name, status):
    spies.results[name] = {"status": status}

    call("POST", path, body)

    assert spies.names() == [name]
    assert spies.invalidated == 1


@pytest.mark.parametrize("path, body, name", ACTIONS)
def test_the_work_does_not_run_on_the_gateways_loop(spies, monkeypatch, path, body, name):
    """A second coroutine on the same loop keeps running while the (slow, blocking) work is going."""
    def slow(deps, *args):
        time.sleep(0.8)   # ssh is a blocking subprocess call
        return OK

    monkeypatch.setattr(plugin_api, "_do_" + name, slow, raising=False)

    async def run():
        ticks = 0
        stop = asyncio.Event()

        async def ticker():
            nonlocal ticks
            while not stop.is_set():
                await asyncio.sleep(0.05)
                ticks += 1

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app()), base_url="http://test") as client:
            task = asyncio.create_task(ticker())
            await asyncio.sleep(0.1)
            got = await client.post(path, json=body)
            before_end = ticks
            stop.set()
            await task
            return got, before_end

    got, ticks = asyncio.run(run())

    assert got.status_code == 200
    assert ticks >= 8, "the loop was blocked by the work: only %d ticks in 0.8 s" % ticks


def test_the_permissions_read_does_not_run_on_the_gateways_loop(spies, monkeypatch):
    def slow(deps):
        time.sleep(0.8)
        return {"status": "ok", "permissions": []}

    monkeypatch.setattr(plugin_api, "_do_permissions", slow, raising=False)

    async def run():
        ticks = 0
        stop = asyncio.Event()

        async def ticker():
            nonlocal ticks
            while not stop.is_set():
                await asyncio.sleep(0.05)
                ticks += 1

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app()), base_url="http://test") as client:
            task = asyncio.create_task(ticker())
            await asyncio.sleep(0.1)
            got = await client.get("/permissions")
            before_end = ticks
            stop.set()
            await task
            return got, before_end

    got, ticks = asyncio.run(run())

    assert got.status_code == 200
    assert ticks >= 8, "the loop was blocked by the read: only %d ticks in 0.8 s" % ticks


# =================================================================================================
# Part B: what the work functions do (the real tool code over the fakes of test_tools.py)
# =================================================================================================

WORDS = "Mach die Tests gruen, «bitte» <b>x</b>\nZeile zwei"


class PageLikeHermes:
    """What a `PageHost` has: state, no `current_session_key()`, no `spawn()`."""

    def __init__(self, state):
        self.state = state


@pytest.fixture
def page(env):
    """The deps the page's work functions get: the tools' deps with a host like `PageHost`."""
    return env.tools.Deps(hermes=PageLikeHermes(env.hermes.state), registry_path=env.path, remote=env.deps.remote)


def stops(env):
    return [(a[0].host, a[1]) for a, _k in env.calls("sessions.stop")]


def answers(env):
    return [(a[1], a[2], a[3], k) for a, k in env.calls("permissions.answer")]


# --- send ----------------------------------------------------------------------------------------


def test_send_gives_the_messenger_the_text_framed_as_the_users_own_words(env, page):
    env.sessions["box1"] = [S_A]
    env.delivery = Delivery(sent=True, reply=Reply(name=S_A.name, body="Tests laufen.", msg_id="m1"),
                            idle=False, error=None)

    out = plugin_api._do_send(page, "box1", S_A.id, WORDS)

    assert out["status"] == "replied" and out["reply"] == "Tests laufen.", out
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert (args[0].host, args[1]) == ("box1", S_A.name)
    assert args[2] == provenance.framed("user_said", WORDS, WORDS)
    assert args[2].splitlines()[0] == "[From Hermes · user_said]"


def test_send_to_a_session_hermes_did_not_start_works_too(env, page):
    env.sessions["box1"] = [S_OUT]    # interactive, nobody tracks it
    env.delivery = Delivery(sent=True, reply=None, idle=False, error=None)

    out = plugin_api._do_send(page, "box1", S_OUT.id, "Hallo")

    assert out["status"] == "sent", out
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert args[1] == S_OUT.name and args[2] == provenance.framed("user_said", "Hallo", "Hallo")


def closing_yields(monkeypatch, delivery):
    """What `handle.close()` returns when the wait ended without a result (the fake's own close reports
    `sent=False, error='closed'`)."""
    import test_tools

    def close(self):
        self.closed = True
        return delivery

    monkeypatch.setattr(test_tools.FakeHandle, "close", close)


def test_send_with_no_reply_in_time_adopts_nothing_and_closes_the_messenger(env, page):
    # Claim corrected (k109, 1st review): the first version expected `sent` here although the fake's close()
    # reports sent=False. What the page answers is what close() yields (the next three tests); this one keeps
    # only: no adoption, the messenger closed.
    env.sessions["box1"] = [S_A]
    env.delivery = None    # the messenger is still waiting for the reply when the wait ends

    plugin_api._do_send(page, "box1", S_A.id, "Stand?")

    assert env.calls("watcher.adopt") == [] and env.calls("watcher.ensure") == [], \
        "a page has no conversation to report to"
    assert [h.closed for h in env.handles] == [True], "the messenger was left running"


def test_send_with_no_result_in_time_and_a_close_that_has_the_reply_answers_replied(env, page, monkeypatch):
    env.sessions["box1"] = [S_A]
    env.delivery = None
    closing_yields(monkeypatch, Delivery(sent=True, reply=Reply(name=S_A.name, body="Spaet, aber da.", msg_id="m9"),
                                         idle=False, error=None))

    out = plugin_api._do_send(page, "box1", S_A.id, "Stand?")

    assert out["status"] == "replied" and out["reply"] == "Spaet, aber da.", out
    assert env.calls("watcher.adopt") == []


def test_send_with_no_result_in_time_and_a_close_that_confirms_the_send_answers_sent(env, page, monkeypatch):
    env.sessions["box1"] = [S_A]
    env.delivery = None
    closing_yields(monkeypatch, Delivery(sent=True, reply=None, idle=False, error=None))

    out = plugin_api._do_send(page, "box1", S_A.id, "Stand?")

    assert out["status"] == "sent", out
    assert env.calls("watcher.adopt") == []


def test_send_with_no_result_in_time_and_a_close_that_did_not_send_answers_not_sent(env, page, monkeypatch):
    env.sessions["box1"] = [S_A]
    env.delivery = None
    closing_yields(monkeypatch, Delivery(sent=False, reply=None, idle=False, error="closed"))

    out = plugin_api._do_send(page, "box1", S_A.id, "Stand?")

    assert out["status"] == "not_sent", out
    assert out.get("error"), "the page needs the reason to show"
    assert out["status"] != "sent", "never `sent` on suspicion (6.3)"


def test_send_with_no_result_in_time_and_the_default_fake_close_is_not_sent(env, page):
    """The fake's own close() says sent=False: the page must not say `sent`."""
    env.sessions["box1"] = [S_A]
    env.delivery = None

    out = plugin_api._do_send(page, "box1", S_A.id, "Stand?")

    assert out["status"] == "not_sent", out


@pytest.mark.parametrize("closed,marked", [
    (Delivery(sent=False, reply=None, idle=False, error="closed"), False),
    (Delivery(sent=True, reply=None, idle=False, error=None), True),
], ids=["close_did_not_send", "close_confirms_the_send"])
def test_a_page_send_to_an_asking_session_marks_it_answered_only_when_closing_confirms_the_send(
        env, page, monkeypatch, closed, marked):
    """k64 on the page path (k115): no reply within the wait, so what close() yields decides the marker."""
    env.sessions["box1"] = [S_ASKING]
    env.delivery = None
    closing_yields(monkeypatch, closed)

    plugin_api._do_send(page, "box1", S_ASKING.id, "Ja, so")

    assert len(env.calls("messenger.start_delivery")) == 1, env.names()
    assert bool(watcher.answered(env.hermes.state, "box1", S_ASKING.id)) is marked


def test_send_to_a_session_the_host_does_not_list_is_not_found_and_sends_nothing(env, page):
    env.sessions["box1"] = [S_A]

    out = plugin_api._do_send(page, "box1", "deadbeef", "Hallo")

    assert out["status"] == "not_found", out
    assert env.calls("messenger.start_delivery") == []


def test_send_to_an_unknown_host_is_not_found_and_asks_no_host(env, page):
    out = plugin_api._do_send(page, "nope", S_A.id, "Hallo")

    assert out["status"] == "not_found", out
    assert env.calls("messenger.start_delivery") == [] and env.calls("sessions.list_sessions") == []


# --- stop ----------------------------------------------------------------------------------------


def own(env, s):
    track_record(env, "box1", s.id)


def followed(env, s):
    followed_record(env, "box1", s.id)


def foreign(env, s):
    pass


@pytest.mark.parametrize("tracking", [own, followed, foreign], ids=["own", "followed", "foreign"])
def test_stop_stops_a_listed_session_whatever_its_tracking_and_asks_nothing(env, page, tracking):
    env.sessions["box1"] = [S_OUT]
    tracking(env, S_OUT)

    out = plugin_api._do_stop(page, "box1", S_OUT.id)

    assert out["status"] == "ok", out
    assert stops(env) == [("box1", S_OUT.id)], "the page's dialog is the confirmation, the model's gate is not asked"


def test_stop_finds_the_session_by_name_too(env, page):
    env.sessions["box1"] = [S_OUT]

    out = plugin_api._do_stop(page, "box1", S_OUT.name)

    assert out["status"] == "ok" and stops(env) == [("box1", S_OUT.id)]


def test_stop_of_a_session_nobody_tracks_and_the_host_does_not_list_is_not_found(env, page):
    env.sessions["box1"] = [S_A]

    out = plugin_api._do_stop(page, "box1", "deadbeef")

    assert out["status"] == "not_found", out
    assert stops(env) == []


def test_stop_on_an_unknown_host_is_not_found(env, page):
    out = plugin_api._do_stop(page, "nope", S_A.id)

    assert out["status"] == "not_found", out
    assert stops(env) == []


# --- permissions ---------------------------------------------------------------------------------

REASON = "tool Bash rm -rf: Zweifel des Richters"
DOUBT_OWN = dict(DOUBT, reason=REASON)
DOUBT_FOLLOWED = dict(DOUBT, id="ev-8", request_id="req-8", session=S_OUT.id, reason="x")
DOUBT_FOREIGN = dict(DOUBT, id="ev-9", request_id="req-9", session=S_B.id, reason="y")


def open_doubts(env):
    track_record(env, "box1", S_A.id)
    followed_record(env, "box1", S_OUT.id)
    env.events[:] = [dict(DOUBT_OWN), dict(DOUBT_FOLLOWED), dict(DOUBT_FOREIGN), dict(FINISHED)]


def test_permissions_lists_the_doubts_of_own_sessions_only(env, page):
    open_doubts(env)

    out = plugin_api._do_permissions(page)

    assert out["status"] == "ok"
    assert [p["request_id"] for p in out["permissions"]] == ["req-7"]
    [shown] = out["permissions"]
    assert shown["id"] == "ev-1" and (shown["host"], shown["session"]) == ("box1", S_A.id)
    assert shown["tool_name"] == "Bash" and shown["tool_input"] == {"command": "rm -rf build"}
    assert shown["reason"] == REASON


def test_permissions_reads_only_it_discards_nothing_and_answers_nothing(env, page):
    open_doubts(env)
    before = copy.deepcopy(env.events)

    plugin_api._do_permissions(page)

    assert env.events == before, "a read must leave every event, also the ones it does not offer"
    assert answers(env) == [] and env.calls("watcher.discard") == []


def test_permissions_offers_nothing_when_no_doubt_is_open(env, page):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(FINISHED)]

    assert plugin_api._do_permissions(page) == {"status": "ok", "permissions": []}


def test_permissions_offers_the_doubt_of_a_session_hermes_no_longer_tracks_to_nobody(env, page):
    env.events[:] = [dict(DOUBT_OWN)]    # no record: another Hermes started it, or it is gone

    assert plugin_api._do_permissions(page)["permissions"] == []


# --- answer --------------------------------------------------------------------------------------


@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_answer_of_an_own_sessions_request_answers_it_as_the_users_word(env, page, decision):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT_OWN), dict(FINISHED)]

    out = plugin_api._do_answer(page, "req-7", decision, "nicht im Build-Ordner")

    assert out["status"] == "ok" and out["decision"] == decision, out
    [(request, behavior, message, kw)] = answers(env)
    assert (request, behavior) == ("req-7", decision)
    if decision == "deny":
        assert "[From Hermes · user_said]" in message and "nicht im Build-Ordner" in message
    assert kw.get("updated_input") is None
    [logged] = judge.decisions(env.hermes.state)
    assert (logged["by"], logged["decision"]) == ("maintainer", decision)
    assert [ev["id"] for ev in env.events] == ["ev-2"], "the answered doubt leaves the inbox, the rest stays"


def test_answer_without_a_message_is_still_framed_as_user_said(env, page):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT_OWN)]

    out = plugin_api._do_answer(page, "req-7", "deny", None)

    assert out["status"] == "ok", out
    [(_r, behavior, message, _kw)] = answers(env)
    assert behavior == "deny" and message.startswith("[From Hermes · user_said]")


def test_answer_takes_the_event_id_as_well(env, page):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT_OWN)]

    out = plugin_api._do_answer(page, "ev-1", "deny", None)

    assert out["status"] == "ok" and answers(env)[0][0] == "req-7"


@pytest.mark.parametrize("decision", ["deny", "allow"])
def test_answer_of_a_followed_sessions_request_is_refused_and_answers_nothing(env, page, decision):
    """k46/k102: its request stays with its starter. Written first: this is the door that must stay shut."""
    followed_record(env, "box1", S_OUT.id)
    env.events[:] = [dict(DOUBT_FOLLOWED)]

    out = plugin_api._do_answer(page, "req-8", decision, "ja")

    assert out["status"] == "rejected", out
    assert S_OUT.id in out["error"] and "box1" in out["error"], out
    assert answers(env) == [], "a followed session's request was answered from the page"
    assert judge.decisions(env.hermes.state) == []


@pytest.mark.parametrize("decision", ["deny", "allow"])
def test_answer_of_a_foreign_sessions_request_is_refused_and_answers_nothing(env, page, decision):
    env.events[:] = [dict(DOUBT_FOREIGN)]    # nobody tracks S_B here

    out = plugin_api._do_answer(page, "req-9", decision, "ja")

    assert out["status"] == "rejected", out
    assert answers(env) == [], "a foreign session's request was answered from the page"
    assert judge.decisions(env.hermes.state) == []


def test_answer_of_an_unknown_request_is_not_found_and_answers_nothing(env, page):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT_OWN)]

    out = plugin_api._do_answer(page, "req-404", "deny", None)

    assert out["status"] == "not_found", out
    assert answers(env) == [] and [ev["id"] for ev in env.events] == ["ev-1"]


@pytest.mark.parametrize("request_id", ["ev-6", "req-10"])
def test_allow_on_ask_user_question_is_refused_and_answers_nothing(env, page, request_id):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(ASK_DOUBT)]

    out = plugin_api._do_answer(page, request_id, "allow", None)

    assert out["status"] == "rejected", out
    assert answers(env) == [], "an allow on AskUserQuestion would block the session"
    assert [ev["id"] for ev in env.events] == ["ev-6"], "the doubt stays open"


def test_deny_on_ask_user_question_with_the_answer_goes_through(env, page):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(ASK_DOUBT)]

    out = plugin_api._do_answer(page, "ev-6", "deny", "Vanille")

    assert out["status"] == "ok", out
    [(request, behavior, message, _kw)] = answers(env)
    assert (request, behavior) == ("req-10", "deny") and "Vanille" in message


def test_allow_on_exit_plan_mode_sends_the_whole_plan_from_the_spool(env, page):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(PLAN_DOUBT)]
    env.spool[:] = [spool_request("req-9", "ExitPlanMode", PLAN_FULL)]

    out = plugin_api._do_answer(page, "ev-5", "allow", None)

    assert out["status"] == "ok", out
    [(request, behavior, _message, kw)] = answers(env)
    assert (request, behavior) == ("req-9", "allow")
    assert kw["updated_input"] == PLAN_FULL, "the allow went out without the spool's full tool input"


def test_a_request_that_waits_no_more_is_not_pending_and_leaves_the_inbox(env, page):
    from claude_code_sessions.permissions import NotPending

    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT_OWN)]
    env.raises["permissions.answer"] = NotPending("box1", "req-7")

    out = plugin_api._do_answer(page, "req-7", "allow", None)

    assert out["status"] == "not_pending", out
    assert env.events == []

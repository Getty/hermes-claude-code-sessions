"""What `/overview` and `/events` do for the column and the status bar item (card k159): the `?view=standby` viewer and
the open permission requests both carry. Driven in-process with FastAPI's TestClient on the router, with a real
Overview on the fake world of test_overview and the real reading of the inbox. No ssh, no Hermes server, no Claude
session, no background poll (`spawn` only records).
"""
import json
import queue
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import claude_code_sessions  # noqa: E402
from claude_code_sessions import overview, watcher  # noqa: E402
from claude_code_sessions.dashboard import plugin_api  # noqa: E402

from test_overview import parts, world  # noqa: E402,F401  (fixtures)

OWN_DOUBT = {"kind": "doubt", "id": "ev-1", "request_id": "req-1", "host": "box1", "session": "3f9a1c20",
             "tool_name": "Bash", "tool_input": {"command": "echo do-not-show"}, "reason": "do-not-show either"}
NAMED = {"request_id": "req-1", "host": "box1", "session": "3f9a1c20", "tool_name": "Bash"}
FOREIGN_DOUBT = dict(OWN_DOUBT, id="ev-2", request_id="req-2", session="c07be455")


@pytest.fixture
def served(parts, world, monkeypatch):
    """The router on a real Overview. `viewers` records who was told to the overview."""
    world.tracked[("box1", "3f9a1c20")] = "own"
    ov = parts.make()
    state = {"ov": ov, "viewers": []}
    monkeypatch.setattr(plugin_api, "_package", lambda: claude_code_sessions)
    monkeypatch.setattr(plugin_api, "_overview", lambda: state["ov"])
    monkeypatch.setattr(plugin_api, "_socket_allowed", lambda ws: True)
    monkeypatch.setattr(plugin_api, "PUSH_CHECK_S", 0.02)
    app = FastAPI()
    app.include_router(plugin_api.router)
    state.update(client=TestClient(app), parts=parts, world=world, inbox=parts.deps.hermes.state)
    return state


def put(served, *doubts):
    served["inbox"].set(watcher._INBOX_KEY, [dict(d) for d in doubts])


@contextmanager
def socket(served, path):
    """Yields `next_frame(timeout)`. The socket lives on a thread that reads only when asked, so that it can close
    it itself at the end (a reader blocked in `receive` cannot be ended from outside)."""
    wanted, frames = queue.Queue(), queue.Queue()

    def read():
        try:
            with served["client"].websocket_connect(path) as sock:
                while wanted.get():
                    frames.put(sock.receive_json())
        except BaseException as exc:  # noqa: BLE001 - the end of the socket
            frames.put(exc)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()

    def next_frame(timeout=5.0):
        wanted.put(True)
        frame = frames.get(timeout=timeout)
        assert isinstance(frame, dict), "the socket ended: %r" % (frame,)
        return frame

    try:
        yield next_frame
    finally:
        wanted.put(False)
        reader.join(5)


def frame_with(next_frame, wanted, within=3.0):
    """The first frame for which `wanted` holds."""
    end = time.monotonic() + within
    while True:
        frame = next_frame(timeout=max(0.01, end - time.monotonic()))
        if wanted(frame):
            return frame
        assert time.monotonic() < end, "no such frame; the last was %s" % frame


def eventually(what, within=3.0):
    end = time.monotonic() + within
    while not what():
        assert time.monotonic() < end
        time.sleep(0.01)


# --- the requests ----------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/overview", "/overview?view=standby"])
def test_a_get_names_the_answerable_requests_without_what_they_ask(served, path):
    put(served, OWN_DOUBT, FOREIGN_DOUBT)
    got = served["client"].get(path)
    assert got.status_code == 200
    assert got.json()["requests"] == [NAMED]
    assert "do-not-show" not in got.text


@pytest.mark.parametrize("path", ["/events", "/events?view=standby"])
def test_a_socket_frame_names_them_too(served, path):
    put(served, OWN_DOUBT, FOREIGN_DOUBT)
    with socket(served, path) as next_frame:
        first = next_frame()
    assert first["requests"] == [NAMED]
    assert "do-not-show" not in json.dumps(first)


@pytest.mark.parametrize("path", ["/events", "/events?view=standby"])
def test_a_new_request_reaches_an_open_socket_without_a_question_to_a_host(served, monkeypatch, path):
    expected = []
    monkeypatch.setattr(served["ov"], "expect_change", lambda: expected.append(True))
    with socket(served, path) as next_frame:
        assert next_frame()["requests"] == []
        asked = dict(served["world"].asked)
        started = time.monotonic()
        put(served, OWN_DOUBT)
        frame_with(next_frame, lambda f: f["requests"] == [NAMED])
        assert time.monotonic() - started < 2, "it waited for something else than the next look"
        assert expected, "the hosts' listings are likely to change now: the poll was not told"
        put(served)
        frame_with(next_frame, lambda f: f["requests"] == [])
        assert served["world"].asked == asked, "a host was asked for it"


def _unreadable(served, monkeypatch):
    state = served["inbox"]
    real = state.get

    def get(key, default=None):
        if key == watcher._INBOX_KEY:
            raise OSError("the inbox cannot be read")
        return real(key, default)

    monkeypatch.setattr(state, "get", get)


def test_an_unreadable_inbox_leaves_requests_out_of_the_get(served, monkeypatch):
    _unreadable(served, monkeypatch)
    got = served["client"].get("/overview?view=standby")
    assert got.status_code == 200
    assert "requests" not in got.json() and got.json()["hosts"]


def test_an_unreadable_inbox_leaves_requests_out_of_the_frames_and_they_go_on(served, monkeypatch):
    _unreadable(served, monkeypatch)
    monkeypatch.setattr(overview, "TICK_S", 0.2)
    with socket(served, "/events?view=standby") as next_frame:
        for _ in range(2):
            frame = next_frame()
            assert "requests" not in frame and frame["hosts"]


def test_requests_that_turn_unreadable_are_never_reported_as_none(served, monkeypatch):
    put(served, OWN_DOUBT)
    monkeypatch.setattr(overview, "TICK_S", 0.2)
    with socket(served, "/events?view=standby") as next_frame:
        assert next_frame()["requests"] == [NAMED]
        _unreadable(served, monkeypatch)
        for _ in range(3):
            assert next_frame().get("requests") != []


# --- who is told to the overview --------------------------------------------------------------


def _record(monkeypatch, ov, seen, tag=""):
    for name in ("viewer_open", "viewer_close", "touch"):
        real = getattr(ov, name)

        def wrapped(*args, _real=real, _name=name, **kwargs):
            seen.append((tag + _name, kwargs.get("standby", False)))
            return _real(*args, **kwargs)

        monkeypatch.setattr(ov, name, wrapped)


@pytest.mark.parametrize("path,standby", [("/events", False), ("/events?view=standby", True),
                                          ("/events?view=other", False)])
def test_a_socket_is_a_viewer_of_its_kind_until_it_closes(served, monkeypatch, path, standby):
    seen = []
    _record(monkeypatch, served["ov"], seen)
    with socket(served, path) as next_frame:
        next_frame()
        assert seen == [("viewer_open", standby)]
        assert served["ov"].wanted()
    eventually(lambda: not served["ov"].wanted())
    assert seen == [("viewer_open", standby), ("viewer_close", standby)]


@pytest.mark.parametrize("path,standby", [("/overview", False), ("/overview?view=standby", True)])
def test_a_get_is_a_viewer_of_its_kind(served, monkeypatch, path, standby):
    seen = []
    _record(monkeypatch, served["ov"], seen)
    served["client"].get(path)
    assert seen == [("touch", standby)]


def test_a_standby_socket_moves_to_the_reloaded_overview_as_a_standby_viewer(served, monkeypatch):
    seen = []
    old, new = served["ov"], served["parts"].make()
    _record(monkeypatch, old, seen, "old ")
    _record(monkeypatch, new, seen, "new ")
    with socket(served, "/events?view=standby") as next_frame:
        next_frame()
        served["ov"] = new
        eventually(lambda: len(seen) >= 3)
        assert seen == [("old viewer_open", True), ("new viewer_open", True), ("old viewer_close", True)]
        assert new.wanted() and not old.wanted()
    eventually(lambda: not new.wanted())


# --- what stands by is content with what the poll left ----------------------------------------


@pytest.mark.parametrize("how", ["get", "socket"])
def test_standby_asks_no_host_while_the_last_snapshot_is_recent_and_the_page_does(served, how):
    parts, world = served["parts"], served["world"]
    served["ov"].snapshot()
    asked = world.asked["box1"]
    parts.clock.t += 30          # past REUSE_S, within a standby turn

    def look(view):
        if how == "get":
            assert served["client"].get("/overview" + view).json()["hosts"]
        else:
            with socket(served, "/events" + view) as next_frame:
                assert next_frame()["hosts"]

    look("?view=standby")
    assert world.asked["box1"] == asked
    look("")
    assert world.asked["box1"] == asked + 1


def test_standby_asks_once_when_there_is_nothing_recent(served):
    served["client"].get("/overview?view=standby")
    assert served["world"].asked["box1"] == 1


# --- a quiet standby socket is not a dead one ------------------------------------------------


def test_a_quiet_standby_socket_gets_frames_well_within_the_pages_quiet_limit(served, monkeypatch):
    page = Path(claude_code_sessions.__file__).parent / "desktop" / "plugin.js"
    quiet_ms = int(re.search(r"const QUIET_MS = (\d+)", page.read_text(encoding="utf-8")).group(1))
    # the repeat is TICK_S, not the slow interval at which the hosts are asked
    assert overview.TICK_S + 1.0 < quiet_ms / 1000 < overview.STANDBY_S
    monkeypatch.setattr(overview, "TICK_S", 0.3)
    with socket(served, "/events?view=standby") as next_frame:
        next_frame()
        asked = dict(served["world"].asked)
        for _ in range(3):
            next_frame(timeout=2)
        assert served["world"].asked == asked

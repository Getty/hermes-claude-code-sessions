"""`GET /transcript` of the Sessions page's backend (card k108, docs/architecture.md 6.9 "Mitlesen"), driven
in-process on `claude_code_sessions/dashboard/plugin_api.py`'s router. No Hermes server, no ssh, no Claude
session: what the route reads is a fake. What the route does with a real registry, a real listing and
ssh is in tests/contract/test_transcript_contract.py.

Decisions of the test writer (not of the maintainer); the worker takes these:
- The route is `GET /transcript?host=<alias>&session=<short id | name | UUID>[&after=<int >= 0>]
  [&messages=<int 1..100>]` on the router, next to `/overview`. A missing `host` or `session`, an `after`
  that is not an integer or is negative, a `messages` that is not an integer from 1 to 100 (k142): `422` (FastAPI's own validation), nothing read.
- The work sits in a synchronous function `plugin_api._read_transcript(host, session, after, messages)` (the way
  `_read_overview` does for `/overview`): it resolves host and session, reads, and returns the JSON object
  of the answer. The handler calls it through `asyncio.to_thread`: ssh must not run on the gateway's loop.
  `after` reaches it as an `int`, or `None` when the query has none; `messages` as an `int`, 10 when the query
  has none. It hands both to `transcript.read_entries`, whose `more` passes through like `omitted`.
- k131: the answer of the read carries `omitted` (bool, True when older messages were left out of a first
  read); the route and `_read_transcript` pass it through unchanged, next to `entries`, `mark`, `reset`
  (shapes of the entries: tests/unit/test_transcript_messages.py). The limit to the last 100 messages is
  the read's, on the way in: the route never gets a full transcript to cut down.
"""
import asyncio
import time

import pytest

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
from fastapi import FastAPI  # noqa: E402

from claude_code_sessions.dashboard import plugin_api  # noqa: E402

ANSWER = {"status": "ok", "host": "box1", "session": "3f9a1c20", "mark": 3, "reset": False, "omitted": True, "more": True,
          "entries": [{"line": 2, "kind": "user", "text": "hi"},
                      {"line": 3, "kind": "tool", "id": "t1", "name": "Bash", "summary": "ls", "input": "{}"},
                      {"line": 4, "kind": "result", "toolUseId": "t1", "text": "a", "isError": False}]}


def app():
    found = FastAPI()
    found.include_router(plugin_api.router)
    return found


def get(path, **params):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app()), base_url="http://test") as client:
            return await client.get(path, params=params)

    return asyncio.run(run())


@pytest.fixture
def seen(monkeypatch):
    calls = []

    def fake(host, session, after=None, messages=10):
        calls.append((host, session, after, messages))
        return ANSWER

    monkeypatch.setattr(plugin_api, "_read_transcript", fake, raising=False)
    return calls


def test_the_router_has_a_get_route_for_the_transcript():
    routes = {r.path: r for r in plugin_api.router.routes}
    assert "/transcript" in routes, sorted(routes)
    assert "GET" in routes["/transcript"].methods


def test_the_route_answers_with_what_the_read_returns_and_hands_it_host_session_and_none(seen):
    got = get("/transcript", host="box1", session="3f9a1c20")

    assert got.status_code == 200 and got.json() == ANSWER
    assert seen == [("box1", "3f9a1c20", None, 10)]


def test_the_mark_reaches_the_read_as_an_integer(seen):
    got = get("/transcript", host="box1", session="3f9a1c20", after="7")

    assert got.status_code == 200
    assert seen == [("box1", "3f9a1c20", 7, 10)] and type(seen[0][2]) is int


def test_the_mark_zero_is_a_mark(seen):
    get("/transcript", host="box1", session="3f9a1c20", after="0")

    assert seen == [("box1", "3f9a1c20", 0, 10)]


@pytest.mark.parametrize("messages", [1, 30, 100])
def test_messages_reaches_the_read_as_an_integer(seen, messages):
    got = get("/transcript", host="box1", session="3f9a1c20", after="7", messages=str(messages))

    assert got.status_code == 200
    assert seen == [("box1", "3f9a1c20", 7, messages)] and type(seen[0][3]) is int


def test_values_with_reserved_characters_arrive_as_one_value_each(seen):
    get("/transcript", host="a&b=c", session="x y&after=5")

    assert seen == [("a&b=c", "x y&after=5", None, 10)]


@pytest.mark.parametrize("params", [
    {"session": "3f9a1c20"},
    {"host": "box1"},
    {},
    {"host": "box1", "session": "3f9a1c20", "after": "abc"},
    {"host": "box1", "session": "3f9a1c20", "after": "-1"},
    {"host": "box1", "session": "3f9a1c20", "after": "1.5"},
    {"host": "box1", "session": "3f9a1c20", "after": ""},
    {"host": "box1", "session": "3f9a1c20", "messages": "0"},
    {"host": "box1", "session": "3f9a1c20", "messages": "101"},
    {"host": "box1", "session": "3f9a1c20", "messages": "-1"},
    {"host": "box1", "session": "3f9a1c20", "messages": "abc"},
    {"host": "box1", "session": "3f9a1c20", "messages": "1.5"},
    {"host": "box1", "session": "3f9a1c20", "messages": ""},
])
def test_a_request_without_host_or_session_or_with_a_bad_number_is_refused_and_reads_nothing(seen, params):
    got = get("/transcript", **params)

    assert got.status_code == 422, got.text
    assert seen == []


def test_the_read_does_not_run_on_the_gateways_loop(monkeypatch):
    """A second coroutine on the same loop keeps running while the (slow, blocking) read is going."""
    def slow(host, session, after=None, messages=10):
        time.sleep(0.8)   # ssh is a blocking subprocess call
        return ANSWER

    monkeypatch.setattr(plugin_api, "_read_transcript", slow, raising=False)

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
            got = await client.get("/transcript", params={"host": "box1", "session": "3f9a1c20"})
            before_end = ticks
            stop.set()
            await task
            return got, before_end

    got, ticks = asyncio.run(run())

    assert got.status_code == 200 and got.json() == ANSWER
    assert ticks >= 8, "the loop was blocked by the read: only %d ticks in 0.8 s" % ticks


@pytest.mark.parametrize("given_messages, expected", [((), 10), ((30,), 30)])
def test_the_answer_of_the_read_goes_through_with_omitted_more_and_every_entry_field(monkeypatch, given_messages,
                                                                                     expected):
    import importlib
    from types import SimpleNamespace

    transcript = importlib.import_module(plugin_api._package().__name__ + ".transcript")
    info = SimpleNamespace(id="3f9a1c20")
    found = SimpleNamespace(deps=SimpleNamespace(remote=lambda host: "remote of " + host))
    monkeypatch.setattr(plugin_api, "_listed", lambda host, session: (found, None, info))
    given = []

    def read(remote, session, after=None, messages=10):
        given.append((remote, session, after, messages))
        return {"entries": ANSWER["entries"], "mark": 3, "reset": False, "omitted": True, "more": True}

    monkeypatch.setattr(transcript, "read_entries", read)

    got = plugin_api._read_transcript("box1", "3f9a1c20", None, *given_messages)

    assert got == ANSWER and given == [("remote of box1", info, None, expected)]

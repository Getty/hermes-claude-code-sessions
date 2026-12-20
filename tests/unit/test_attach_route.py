"""`GET /attach` of the Sessions page's backend (card k110, docs/architecture.md 6.9 "Fremde Sitzung wartet"),
driven in-process on `claude_code_sessions/dashboard/plugin_api.py`'s router, as tests/unit/test_transcript_route.py
does. What the route does with a real registry, a real listing and ssh is in tests/contract/test_attach_contract.py.

Decisions of the test writer (not of the maintainer); the worker takes these:
- The command reaches the page through its own route, not through a field on the overview's session rows:
  `GET /attach?host=<alias>&session=<short id | name | UUID>` answers
  `{"status": "ok", "host": <alias>, "session": <the listed short id>, "command": <str>}`.
  Why a route: the k106 contract fixed the session keys exactly (tests/unit/test_overview.py SESSION_KEYS), and
  a field would put a command line on every row of every frame (every 10 s) for sessions nobody opened; the
  page asks once, when a blocked followed/foreign session's conversation is open. The route checks host and
  session against the registry and the host's listing, so an id the listing does not carry never reaches a
  command line (404), and `attach.attach_command` validates again.
- The work sits in a synchronous function `plugin_api._read_attach(host, session) -> dict` (like
  `_read_transcript`), the handler calls it through `asyncio.to_thread`. A missing `host` or `session`: `422`,
  nothing read.
- The route's statuses (contract test): 404 for a host that is not in the registry or a session the host does
  not list, 502 for a host that does not answer, 401 without the token.
"""
import asyncio
import time

import pytest

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
from fastapi import FastAPI  # noqa: E402

from claude_code_sessions.dashboard import plugin_api  # noqa: E402

ANSWER = {"status": "ok", "host": "box1", "session": "3f9a1c20",
          "command": "ssh -t box1 -- 'bash -lc '\"'\"'claude attach 3f9a1c20'\"'\"''"}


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

    def fake(host, session):
        calls.append((host, session))
        return ANSWER

    monkeypatch.setattr(plugin_api, "_read_attach", fake, raising=False)
    return calls


def test_the_router_has_a_get_route_for_the_attach_command():
    routes = {r.path: r for r in plugin_api.router.routes}
    assert "/attach" in routes, sorted(routes)
    assert "GET" in routes["/attach"].methods


def test_the_route_answers_with_what_the_read_returns_and_hands_it_host_and_session(seen):
    got = get("/attach", host="box1", session="3f9a1c20")

    assert got.status_code == 200 and got.json() == ANSWER
    assert seen == [("box1", "3f9a1c20")]


def test_values_with_reserved_characters_arrive_as_one_value_each(seen):
    get("/attach", host="a&b=c", session="x y&z=5")

    assert seen == [("a&b=c", "x y&z=5")]


@pytest.mark.parametrize("params", [{"session": "3f9a1c20"}, {"host": "box1"}, {}])
def test_a_request_without_host_or_session_is_refused_and_reads_nothing(seen, params):
    got = get("/attach", **params)

    assert got.status_code == 422, got.text
    assert seen == []


def test_the_read_does_not_run_on_the_gateways_loop(monkeypatch):
    def slow(host, session):
        time.sleep(0.8)   # the listing is an ssh call
        return ANSWER

    monkeypatch.setattr(plugin_api, "_read_attach", slow, raising=False)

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
            got = await client.get("/attach", params={"host": "box1", "session": "3f9a1c20"})
            before_end = ticks
            stop.set()
            await task
            return got, before_end

    got, ticks = asyncio.run(run())

    assert got.status_code == 200 and got.json() == ANSWER
    assert ticks >= 8, "the loop was blocked by the read: only %d ticks in 0.8 s" % ticks

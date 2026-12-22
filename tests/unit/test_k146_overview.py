"""k146 (3), (5), (6), (8): the page's stop, and the polls behind an open page.

(3) The cleanup after a stop (`permissions.drop`) hangs; the answer of the successful stop must be there
within ANSWER_S, far under the page's 30 s limit (bound chosen by the test writer).
(5) Two module copies in one process, as Hermes loads one per profile; the first profile's copy serves every
page. That the running Hermes calls the other copy's unload callback is not shown here.
(6) One registry file, two spellings (through a symlinked home).
(8) The loop's default thread pool is full; an open socket must still push.
"""
import asyncio
import concurrent.futures
import contextvars
import importlib
import queue
import threading
import time
from types import SimpleNamespace

import pytest

import plugin_copy
from claude_code_sessions import overview, permissions, sessions, tools
from claude_code_sessions.hermes_host import HermesHost
from claude_code_sessions.remote import Remote
from fakes import posix_only

# --- (3) a host that hangs after `claude stop` worked ----------------------------------------------

HOST, SHORT = "box1", "3f9a1c20"
ANSWER_S = 3.0


def test_a_successful_stop_is_answered_while_the_cleanup_hangs(tmp_path, monkeypatch):
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(plugin_copy.REGISTRY, encoding="utf-8")
    deps = tools.Deps(hermes=SimpleNamespace(state=plugin_copy.Store()), registry_path=path,
                      remote=lambda alias: Remote(host=alias))
    info = sessions.SessionInfo(id=SHORT, session_id="6f0c1d2e-3a4b-4c5d-8e9f-0a1b2c3d4e5f", cwd="/srv/dev/alpha",
                                kind="background", name="a", state="working")
    hang, cleaning, cleaned, stopped, answer = threading.Event(), threading.Event(), threading.Event(), [], []

    def drop(remote, session_id, short_id):
        cleaning.set()
        hang.wait(30)
        cleaned.set()

    monkeypatch.setattr(sessions, "list_sessions", lambda remote: [info])
    monkeypatch.setattr(sessions, "stop", lambda remote, id: stopped.append(id))
    monkeypatch.setattr(permissions, "drop", drop)
    page = threading.Thread(target=lambda: answer.append(tools.page_stop(deps, HOST, SHORT)), daemon=True)
    page.start()
    try:
        assert cleaning.wait(10), "the cleanup never ran: the test proves nothing"
        assert stopped == [SHORT]
        page.join(ANSWER_S)
        assert answer, "the stop worked, but its answer waits for the hanging cleanup"
        assert answer[0]["status"] == "ok", answer
    finally:
        hang.set()
        page.join(10)
    assert cleaned.wait(10), "the cleanup was given up, not finished"


# --- (5) switched off in a profile whose page another module copy serves ---------------------------

FIRST, SECOND = "hccs_k146_first", "hccs_k146_second"


@pytest.fixture
def two_copies(tmp_path, monkeypatch):
    """Profile a's copy serves the pages of a and b; b's plugin is loaded as its own copy."""
    asked, homes, watched, ctxs = {"a": 0, "b": 0}, {}, [], []
    for p in asked:
        homes[p] = tmp_path / p
        homes[p].mkdir()
        (homes[p] / "claude-code-sessions.yaml").write_text(
            plugin_copy.REGISTRY.replace("box1", "box-" + p), encoding="utf-8")
    before = set(threading.enumerate())
    copies = {"a": plugin_copy.load(FIRST), "b": plugin_copy.load(SECOND)}
    serving = copies["a"]

    def listed(remote):
        asked[remote.host[-1]] += 1
        return []

    for copy in copies.values():
        monkeypatch.setattr(copy.sessions, "list_sessions", listed)
        monkeypatch.setattr(copy.overview, "TICK_S", 0.02)

    def load(profile):
        monkeypatch.setenv("HERMES_HOME", str(homes[profile]))
        ctx = plugin_copy.Ctx()
        copies[profile].hermes_host.HermesHost(ctx)
        ctxs.append(ctx)
        return ctx

    def watch(profile):
        deps = SimpleNamespace(hermes=SimpleNamespace(state=plugin_copy.Store()),
                               registry_path=homes[profile] / "claude-code-sessions.yaml",
                               remote=lambda alias: serving.tools.Remote(host=alias))
        watched.append(serving.overview.for_deps(deps))
        watched[-1].viewer_open()

    yield SimpleNamespace(load=load, watch=watch, asked=asked)
    for ctx in ctxs:
        ctx.unload()
    for found in watched:
        found.viewer_close()
    for thread in set(threading.enumerate()) - before:
        if thread.name.startswith("claude_code_sessions-"):
            thread.join(10)
            assert not thread.is_alive(), "%s outlives the test" % thread.name
    for copy in copies.values():
        copy.overview.reset()
    for name in (FIRST, SECOND):
        plugin_copy.evict(name)


def grows(asked, p):
    before = asked[p]
    end = time.monotonic() + 10
    while time.monotonic() < end and asked[p] < before + 3:
        time.sleep(0.01)
    return asked[p] >= before + 3


def test_switching_off_a_later_profile_ends_the_poll_of_its_page(two_copies):
    two_copies.load("a")
    b = two_copies.load("b")
    two_copies.watch("a")
    two_copies.watch("b")
    assert grows(two_copies.asked, "a") and grows(two_copies.asked, "b")
    b.unload()
    assert plugin_copy.settles(lambda: two_copies.asked["b"]), "the page of the switched-off profile still polls"
    assert grows(two_copies.asked, "a"), "the first profile's page stopped polling too"
    two_copies.load("b")
    two_copies.watch("b")
    assert grows(two_copies.asked, "b"), "no poll after the profile's plugin was loaded again"


# --- (6) a symlinked home is the same home ---------------------------------------------------------


@pytest.fixture
def linked(tmp_path, monkeypatch):
    real = tmp_path / "real-home"
    real.mkdir()
    (real / "claude-code-sessions.yaml").write_text(plugin_copy.REGISTRY, encoding="utf-8")
    link = tmp_path / "linked-home"
    link.symlink_to(real, target_is_directory=True)
    ctxs = []

    def load(home):
        monkeypatch.setenv("HERMES_HOME", str(home))
        ctx = plugin_copy.Ctx()
        HermesHost(ctx)
        ctxs.append(ctx)
        return ctx

    def page(home):
        """A watched page of `home`; returns how many polls a fresh overview of that spelling starts."""
        spawned = []
        found = overview.Overview(SimpleNamespace(registry_path=home / "claude-code-sessions.yaml"),
                                  spawn=spawned.append)
        found.touch()
        return len(spawned)

    yield SimpleNamespace(homes={"real": real, "link": link}, load=load, page=page)
    for ctx in ctxs:
        ctx.unload()


@posix_only("a symlink needs a privilege on Windows")
@pytest.mark.parametrize("plugin, seen_by", [("link", "real"), ("real", "link")])
def test_an_unload_stops_the_page_of_the_same_home_spelled_otherwise(linked, plugin, seen_by):
    ctx = linked.load(linked.homes[plugin])
    assert linked.page(linked.homes[seen_by]) == 1
    ctx.unload()
    assert linked.page(linked.homes[seen_by]) == 0, "the same home under its other name still polls"


@posix_only("a symlink needs a privilege on Windows")
def test_a_load_under_the_other_spelling_allows_the_poll_again(linked):
    """The reverse direction: a load under the other spelling lifts the stop (red today)."""
    linked.load(linked.homes["link"]).unload()
    linked.load(linked.homes["real"])
    assert linked.page(linked.homes["link"]) == 1
    assert linked.page(linked.homes["real"]) == 1


# --- (8) socket ticks and the loop's default thread pool -------------------------------------------


def test_an_open_socket_pushes_while_the_default_thread_pool_is_full(monkeypatch):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from claude_code_sessions.dashboard import plugin_api
    from test_overview_socket import PAYLOAD, FakeOverview

    found, pool = FakeOverview(), concurrent.futures.ThreadPoolExecutor(max_workers=1)

    def allowed(ws):   # runs on the server's loop
        asyncio.get_running_loop().set_default_executor(pool)
        return True

    monkeypatch.setattr(plugin_api, "_socket_allowed", allowed)
    monkeypatch.setattr(plugin_api, "_overview", lambda: found)
    monkeypatch.setattr(plugin_api, "PUSH_CHECK_S", 0.02)
    package = plugin_api._package()
    monkeypatch.setattr(importlib.import_module(package.__name__ + ".overview"), "TICK_S", 600)
    app = fastapi.FastAPI()
    app.include_router(plugin_api.router)
    frames, release = queue.Queue(), threading.Event()

    def read(sock):
        try:
            while True:
                frames.put(sock.receive_json())
        except BaseException:  # noqa: BLE001 - the end of the socket
            return

    with TestClient(app).websocket_connect("/events") as sock:
        threading.Thread(target=read, args=(sock,), daemon=True).start()
        try:
            assert frames.get(timeout=10) == PAYLOAD
            busy = threading.Event()
            pool.submit(lambda: (busy.set(), release.wait(30)))
            assert busy.wait(10), "the pool was never filled: the test proves nothing"
            changed = {**PAYLOAD, "generatedAt": PAYLOAD["generatedAt"] + 1}
            found.latest = lambda: (2, changed)
            try:
                assert frames.get(timeout=ANSWER_S) == changed
            except queue.Empty:
                pytest.fail("the socket's tick waits for a free thread of the default pool")
        finally:
            release.set()
            sock.close()


def test_the_sockets_own_thread_keeps_the_profile_and_ends_with_the_socket(monkeypatch):
    """The dashboard binds the profile in the request's context; the look every `PUSH_CHECK_S` needs it."""
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from claude_code_sessions.dashboard import plugin_api
    from test_overview_socket import FakeOverview

    profile, looks, found = contextvars.ContextVar("profile", default=None), [], FakeOverview()

    def allowed(ws):
        profile.set("b")
        return True

    def view():
        looks.append((profile.get(), threading.current_thread().name))
        return found

    monkeypatch.setattr(plugin_api, "_socket_allowed", allowed)
    monkeypatch.setattr(plugin_api, "_overview", view)
    monkeypatch.setattr(plugin_api, "PUSH_CHECK_S", 0.02)
    app = fastapi.FastAPI()
    app.include_router(plugin_api.router)

    def socket_threads():
        return [t for t in threading.enumerate() if t.name.startswith("claude_code_sessions-socket")]

    def wait_for(condition):
        end = time.monotonic() + 10
        while time.monotonic() < end and not condition():
            time.sleep(0.01)
        return condition()

    with TestClient(app).websocket_connect("/events") as sock:
        sock.receive_json()
        assert wait_for(lambda: len(looks) > 3), looks
        sock.close()
    assert {seen for seen, _ in looks} == {"b"}
    ticks = {name for _, name in looks[1:]}
    assert len(ticks) == 1 and ticks.pop().startswith("claude_code_sessions-socket"), looks
    assert wait_for(lambda: not socket_threads()), "the socket's thread outlives the socket"

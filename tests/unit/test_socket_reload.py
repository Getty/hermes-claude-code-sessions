"""k121: a page socket held open across a plugin reload gets fresh data without a click. Real router, real
Overview, real HermesHost; the reload is the loader's (a new module copy). No ssh: list_sessions is a fake."""
import queue
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import plugin_copy
from claude_code_sessions.dashboard import plugin_api

AGENT = "hccs_draft_agent"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "claude-code-sessions.yaml").write_text(plugin_copy.REGISTRY, encoding="utf-8")
    monkeypatch.setattr(plugin_api, "AGENT_MODULE", AGENT)
    monkeypatch.setattr(plugin_api, "PUSH_CHECK_S", 0.02)
    monkeypatch.setattr(plugin_api, "_socket_allowed", lambda ws: True)
    host = {"name": "before", "asked": 0}
    ctxs = []

    def load():
        package = plugin_copy.load(AGENT)
        sessions = package.sessions

        def listed(remote):
            host["asked"] += 1
            return [sessions.SessionInfo(id="3f9a1c20", session_id=None, cwd="/srv/dev/alpha", kind="background",
                                         name=host["name"], state="working")]

        monkeypatch.setattr(sessions, "list_sessions", listed)
        monkeypatch.setattr(package.overview, "TICK_S", 0.05)
        ctx = plugin_copy.Ctx()
        package.hermes_host.HermesHost(ctx)
        ctxs.append(ctx)
        return ctx

    app = FastAPI()
    app.include_router(plugin_api.router)
    yield load, host, TestClient(app)
    for ctx in ctxs:
        ctx.unload()
    plugin_copy.evict(AGENT)


def read(sock, frames):
    try:
        while True:
            frames.put(sock.receive_json())
    except BaseException:  # noqa: BLE001 - the end of the socket
        return


def names(frame):
    return [s["name"] for h in frame["hosts"] for s in h["sessions"]]


def sees(frames, name, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if names(frames.get(timeout=0.1)) == [name]:
                return True
        except queue.Empty:
            pass
    return False


@pytest.mark.parametrize("how", ["reload", "off_and_on_later"])
def test_an_open_page_gets_fresh_data_after_a_reload(rig, how):
    load, host, client = rig
    first = load()
    frames = queue.Queue()
    with client.websocket_connect("/events") as sock:
        threading.Thread(target=read, args=(sock, frames), daemon=True).start()
        assert sees(frames, "before")
        first.unload()
        if how == "off_and_on_later":
            time.sleep(0.3)
        load()
        host["name"] = "after"
        assert sees(frames, "after"), "the open page still shows the data from before the reload"
        sock.close()
    assert plugin_copy.settles(lambda: host["asked"]), "the hosts are still asked after the socket closed"


def test_an_unloaded_plugin_is_not_asked_for_the_open_page(rig):
    """Pin (green today): switched off and not loaded again, the held socket starts no question."""
    load, host, client = rig
    first = load()
    frames = queue.Queue()
    with client.websocket_connect("/events") as sock:
        threading.Thread(target=read, args=(sock, frames), daemon=True).start()
        assert sees(frames, "before")
        first.unload()
        assert plugin_copy.settles(lambda: host["asked"]), "the unloaded plugin is still asked"
        settled = host["asked"]
        time.sleep(0.4)
        assert host["asked"] == settled
        sock.close()

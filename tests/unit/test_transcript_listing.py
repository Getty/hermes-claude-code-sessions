"""k113: a host removed between the check and the listing is 404; the transcript read reuses a listing as old as
the poll's cadence (TICK_S)."""
import pytest

pytest.importorskip("fastapi")
import claude_code_sessions
from claude_code_sessions import overview, registry, sessions, transcript
from claude_code_sessions.dashboard import plugin_api
from test_command import REGISTRY, S_A, Clock
from test_transcript_route import get


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(REGISTRY, encoding="utf-8")
    monkeypatch.setattr(plugin_api, "_package", lambda: claude_code_sessions)
    asked = []
    monkeypatch.setattr(sessions, "list_sessions", lambda remote: asked.append(remote.host) or [S_A])
    monkeypatch.setattr(sessions, "remote_home", lambda remote: "/home/tester")
    monkeypatch.setattr(transcript, "read_entries", lambda *a: {"entries": [], "mark": 0, "reset": False})
    clock = Clock()
    found = plugin_api._overview()
    overview._overviews[str(path)] = overview.Overview(found.deps, clock=clock, wall=clock.wall, spawn=lambda fn: None)
    return path, clock, asked


def read():
    return get("/transcript", host="box1", session=S_A.id)


@pytest.mark.parametrize("route", ["/transcript", "/attach"])
def test_a_host_removed_between_check_and_listing_is_404(rig, monkeypatch, route):
    path, _clock, asked = rig
    real = registry.load
    calls = []

    def load(p):
        found = real(p)
        if not calls:   # removed right after the route's own check
            path.write_text("hosts: {}\n", encoding="utf-8")
        calls.append(p)
        return found

    monkeypatch.setattr(registry, "load", load)
    got = get(route, host="box1", session=S_A.id)
    assert got.status_code == 404, (got.status_code, got.text)
    assert "box1" in got.json()["detail"] and not asked


def test_a_read_within_the_polls_cadence_does_not_list_the_host_again(rig):
    _path, clock, asked = rig
    assert read().status_code == 200
    clock.t += overview.TICK_S - 1
    assert read().status_code == 200
    assert asked == ["box1"], "the host was listed %d times within one tick" % len(asked)


def test_a_read_after_the_cadence_lists_again(rig):
    """Pin (green today)."""
    _path, clock, asked = rig
    read()
    clock.t += overview.TICK_S + 1
    read()
    assert asked == ["box1", "box1"]


def test_a_session_missing_in_a_reused_listing_is_listed_once_afresh(rig, monkeypatch):
    _path, clock, asked = rig
    listing = []
    monkeypatch.setattr(sessions, "list_sessions", lambda remote: asked.append(remote.host) or list(listing))
    assert read().status_code == 404 and asked == ["box1"], "a fresh listing is not asked twice"
    listing.append(S_A)          # the session started after that listing
    clock.t += 1
    got = read()
    assert got.status_code == 200, (got.status_code, got.text)
    assert asked == ["box1", "box1"]


def test_an_unknown_session_in_a_reused_listing_costs_one_fresh_listing(rig):
    _path, clock, asked = rig
    assert read().status_code == 200
    clock.t += 1
    assert get("/transcript", host="box1", session="nosuch").status_code == 404
    assert asked == ["box1", "box1"], "the host was listed %d times" % len(asked)

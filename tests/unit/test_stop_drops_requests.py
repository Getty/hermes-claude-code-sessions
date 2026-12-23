"""k81: a stop or remove (tool and page) drops the open requests of exactly that session from the spool and
its open doubt events. A failed stop drops nothing; a failed cleanup leaves the stop successful. A file name
in the spool never leads to a removal outside the folder. A session stopped outside Hermes is not covered
(card decision).

The spool is real files reached through tests/fake_ssh (HOME in tmp_path); only `claude stop`, `claude rm`
and the listing are replaced. The doubt event of a request is what `watcher._add_event` writes.
"""
import json

import pytest

from claude_code_sessions import sessions, tools, watcher
from claude_code_sessions.remote import Remote
from fakes import FAKE_SSH_WORDS, posix_only
from test_watcher import A_WORK, HOST, OTHER, FakeHermes, events, track

REGISTRY = "hosts:\n  box1:\n    commands: [claude]\n"


class World:
    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path
        home = tmp_path / "home"
        self.spool = home / ".local" / "state" / "hermes-claude-code-sessions" / "spool"
        self.spool.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
        # A stop answers after CLEANUP_WAIT_S and leaves the cleanup running (k146); these tests are about
        # what the cleanup does, so they wait for its end, however long a shell takes to start here.
        monkeypatch.setattr(tools, "CLEANUP_WAIT_S", 120)
        monkeypatch.chdir(tmp_path)   # anything a file name would run or remove by a relative path lands here
        path = tmp_path / "claude-code-sessions.yaml"
        path.write_text(REGISTRY, encoding="utf-8")
        self.hermes = FakeHermes(wake_ok=False)
        self.deps = tools.Deps(hermes=self.hermes, registry_path=path,
                               remote=lambda alias: Remote(host=alias, ssh=FAKE_SSH_WORDS))
        self.stopped = []
        monkeypatch.setattr(sessions, "stop", lambda remote, id: self.stopped.append(id))
        monkeypatch.setattr(sessions, "remove", lambda remote, id: self.stopped.append(id))
        monkeypatch.setattr(sessions, "list_sessions", lambda remote: [A_WORK, OTHER])

    def file(self, request_id, session_id, command="x"):
        (self.spool / (request_id + ".req")).write_text(json.dumps(
            {"session_id": session_id, "tool_name": "Bash", "tool_input": {"command": command}}), "utf-8")

    def doubt(self, request_id, short_id, host=HOST):
        watcher._add_event(self.hermes.state, "doubt", host, short_id, "t", request_id=request_id,
                           tool_name="Bash", tool_input={}, reason="r")

    def asks(self, request_id, session):
        self.file(request_id, session.session_id)
        self.doubt(request_id, session.id)

    def waiting(self):
        return sorted(p.name[:-len(".req")] for p in self.spool.glob("*.req"))

    def doubts(self):
        return sorted(e["request_id"] for e in events(self.hermes, "doubt"))

    def two_sessions_ask(self, *, uuid_known=True):
        track(self.hermes)
        if uuid_known:
            records = watcher._tracked(self.hermes.state, HOST)
            records[A_WORK.id]["session_id"] = A_WORK.session_id
            watcher._set_tracked(self.hermes.state, HOST, records)
        self.asks("req-a1", A_WORK)
        self.asks("req-a2", A_WORK)
        self.asks("req-b", OTHER)

    def stop(self):
        return json.loads(tools.claude_sessions({"action": "stop", "host": HOST, "session": A_WORK.id}, self.deps))


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


@pytest.mark.parametrize("uuid_known", [True, False], ids=["listed_before", "uuid_not_yet_known"])
def test_stop_drops_the_requests_and_doubts_of_that_session_only(world, uuid_known):
    world.two_sessions_ask(uuid_known=uuid_known)
    assert world.stop()["status"] == "ok"
    assert world.waiting() == ["req-b"]
    assert world.doubts() == ["req-b"]


def test_remove_drops_them_too(world):
    world.two_sessions_ask()
    args = {"action": "remove", "host": HOST, "session": A_WORK.id}
    asked = tools._sessions_remove(args, world.deps)
    out = tools._sessions_remove(args, world.deps, approved=tools.confirm_gate.dialog_text(asked["description"]))
    assert out["status"] == "ok", out
    assert world.waiting() == ["req-b"] and world.doubts() == ["req-b"]


def test_the_pages_stop_of_a_session_hermes_did_not_start_drops_them(world):
    world.asks("req-b", OTHER)
    world.asks("req-a1", A_WORK)
    assert tools.page_stop(world.deps, HOST, OTHER.id)["status"] == "ok"
    assert world.waiting() == ["req-a1"] and world.doubts() == ["req-a1"]


def test_only_exactly_that_session_is_matched(world):
    """Another session whose request text names the stopped one, a UUID that only starts like it, the same
    short id on another host and an event that is no doubt all stay."""
    world.two_sessions_ask()
    world.file("req-mentions", OTHER.session_id, command='"session_id": "%s" %s' % (A_WORK.session_id, A_WORK.id))
    world.file("req-longer", A_WORK.session_id + "0")
    world.doubt("req-elsewhere", A_WORK.id, host="box2")
    watcher._add_event(world.hermes.state, "finished", HOST, A_WORK.id, "done")
    assert world.stop()["status"] == "ok"
    assert world.waiting() == ["req-b", "req-longer", "req-mentions"]
    assert world.doubts() == ["req-b", "req-elsewhere"]
    assert len(events(world.hermes, "finished")) == 1


ODD_NAMES = ["*", "-rf", "a b", "$(touch PWNED)", "; touch PWNED", "..", "req-?", "[r]eq-b", "-"]


@posix_only("file names Windows does not allow")
def test_an_odd_file_name_never_reaches_a_removal_outside_the_folder(world):
    world.two_sessions_ask()
    for name in ODD_NAMES:
        world.file(name, A_WORK.session_id)
    canaries = [world.spool.parent / "keep.req", world.spool.parent / "keep", world.root / "keep.req",
                world.root / "home" / "keep.req"]
    for canary in canaries:
        canary.write_text("keep", "utf-8")
    # NUL bytes in a request file forge a second (id, body) pair in the listing: an id that is a path
    forged = json.dumps({"session_id": A_WORK.session_id, "tool_name": "Bash", "tool_input": {}})
    (world.spool / "a-nul.req").write_bytes(b"{}\0../keep\0" + forged.encode())
    assert world.stop()["status"] == "ok"
    assert [str(c) for c in canaries if not c.exists()] == []
    assert list(world.root.rglob("PWNED")) == []
    left = world.waiting()
    assert "req-b" in left and "req-a1" not in left and "req-a2" not in left, left


def test_a_failing_stop_drops_nothing(world, monkeypatch):
    """Pin (green)."""
    world.two_sessions_ask()

    def fails(remote, id):
        raise sessions.SessionError("claude stop failed")

    monkeypatch.setattr(sessions, "stop", fails)
    assert world.stop()["status"] == "error"
    assert world.waiting() == ["req-a1", "req-a2", "req-b"] and len(world.doubts()) == 3


def test_a_failing_cleanup_leaves_the_stop_successful(world, monkeypatch):
    """Pin (green without a cleanup): the stop worked, then the host cannot be reached any more."""
    world.two_sessions_ask()
    monkeypatch.setenv("FAKE_SSH_MODE", "refused")
    assert world.stop()["status"] == "ok"
    assert world.stopped == [A_WORK.id]

"""`claude_sessions list` on the one data source of the overview (card k106, docs/architecture.md 6.9).

The answer keeps its shape, `{"status": "ok", "hosts": [{"host", "sessions": [...]} | {"host", "error"}]}`,
and its session keys (`id`, `name`, `state`, `status`, `cwd`, `kind`, `waiting_for`, `session_id`, `entry`,
`tracking`: the tool's own names, not the page's). What changes: all hosts are asked at the same time, a
host that hangs is an `error` row after its deadline and holds nobody up, and the listing is the one the
page reads (`overview.for_deps(deps)`), so a result younger than 5 s is shared.

Uses the `env` fixture of test_tools.py (fakes for `sessions.*`, a real registry file, no ssh).
Decisions of the test writer (not of the maintainer): `start`, `stop`, `remove`, `follow` and `unfollow`
make the next `list` ask the hosts again (a model that starts a session and lists must see it); tracking
is read when the answer is built.
"""
import time

from test_tools import S_A, S_B, S_OUT, env, track_record  # noqa: F401  (env is a fixture)

from claude_code_sessions import sessions
from claude_code_sessions.remote import RemoteError
from claude_code_sessions.sessions import SessionInfo

LIST_KEYS = {"id", "name", "state", "status", "cwd", "kind", "waiting_for", "session_id", "entry", "tracking"}


def overview_mod():
    from claude_code_sessions import overview

    return overview


def test_list_keeps_its_answer_shape(env):
    env.sessions["box1"] = [S_A, S_OUT]
    env.sessions["box2"] = RemoteError("box2", "unreachable", "no route")
    out = env.call("claude_sessions", action="list")
    assert set(out) == {"status", "hosts"} and out["status"] == "ok"
    ok, down = out["hosts"]
    assert set(ok) == {"host", "sessions"} and ok["host"] == "box1"
    assert all(set(s) == LIST_KEYS for s in ok["sessions"]), ok["sessions"]
    assert {s["id"]: s["kind"] for s in ok["sessions"]} == {S_A.id: "background", S_OUT.id: "interactive"}
    assert set(down) == {"host", "error"} and down["host"] == "box2" and "box2" in down["error"]


def test_list_asks_all_hosts_at_the_same_time(env, monkeypatch):
    import threading

    both = threading.Barrier(2, timeout=5)

    def meet(remote):
        both.wait()
        return []

    monkeypatch.setattr(sessions, "list_sessions", meet)
    out = env.call("claude_sessions", action="list")
    assert all("sessions" in row for row in out["hosts"]), out


def test_a_hanging_host_no_longer_holds_up_the_others(env, monkeypatch):
    import threading

    release = threading.Event()

    def list_sessions(remote):
        if remote.host == "box1":
            release.wait(30)
            return []
        return [SessionInfo(id="9d42e8a1", cwd="/srv/dev/gamma", state="working")]

    monkeypatch.setattr(sessions, "list_sessions", list_sessions)
    monkeypatch.setattr(overview_mod(), "HOST_DEADLINE_S", 0.3)
    try:
        started = time.monotonic()
        out = env.call("claude_sessions", action="list")
        assert time.monotonic() - started < 5
    finally:
        release.set()
    rows = {row["host"]: row for row in out["hosts"]}
    assert [r["host"] for r in out["hosts"]] == ["box1", "box2"]
    assert set(rows["box1"]) == {"host", "error"} and rows["box1"]["error"], rows["box1"]
    assert [s["entry"] for s in rows["box2"]["sessions"]] == ["gamma"]


def test_list_and_the_page_share_one_listing(env):
    env.sessions["box1"] = [S_A]
    env.call("claude_sessions", action="list", host="box1")
    page = overview_mod().for_deps(env.deps).snapshot(host="box1")
    assert [s["id"] for s in page["hosts"][0]["sessions"]] == [S_A.id]
    assert len(env.calls("sessions.list_sessions")) == 1, "the page reused the result the tool had just read"


def test_list_reads_tracking_when_it_answers_not_when_it_asked_the_host(env):
    env.sessions["box1"] = [S_A]
    first = env.call("claude_sessions", action="list", host="box1")["hosts"][0]["sessions"][0]
    assert first["tracking"] == "foreign"
    out = env.call("claude_sessions", action="follow", host="box1", session=S_A.id)
    assert out["status"] == "ok", out
    again = env.call("claude_sessions", action="list", host="box1")["hosts"][0]["sessions"][0]
    assert again["tracking"] == "followed"


def test_list_after_stop_asks_the_host_again(env):
    env.sessions["box1"] = [S_A]
    assert len(env.call("claude_sessions", action="list", host="box1")["hosts"][0]["sessions"]) == 1
    track_record(env, "box1", S_A.id)
    out = env.call("claude_sessions", action="stop", host="box1", session=S_A.id)
    assert out["status"] == "ok", out
    env.sessions["box1"] = []
    assert env.call("claude_sessions", action="list", host="box1")["hosts"][0]["sessions"] == [], \
        "list showed the stopped session from a result younger than 5 s"


def test_list_after_start_shows_the_new_session(env):
    env.sessions["box1"] = [S_A]
    env.call("claude_sessions", action="list", host="box1")
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="Mach etwas", confirm=True)
    assert out["status"] == "ok", out
    env.sessions["box1"] = [S_A, S_B]
    ids = [s["id"] for s in env.call("claude_sessions", action="list", host="box1")["hosts"][0]["sessions"]]
    assert ids == [S_A.id, S_B.id]

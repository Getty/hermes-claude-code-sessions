"""The one data source of the overview page, `claude_sessions list` and `/claude-sessions` (card k106,
docs/architecture.md 6.9). No ssh, no Hermes, no Claude session, no waiting except the 0.3 s deadline of
the hanging-host tests: the clock, the wall clock and the sleep of the poll loop are injected.

`sessions.list_sessions`, `sessions.remote_home` and `watcher.tracking` are replaced by recording fakes
(the module calls them through their modules, like the tools do). `remote.run` is faked too, for the lookup
of the entries' real folders (k156).

Decisions of the test writer (not of the maintainer); the worker takes these names (module
`claude_code_sessions/overview.py`):

- Module constants, read at call time (tests patch them): `HOST_DEADLINE_S = 15` (per host), `TICK_S = 10`
  (poll interval), `REUSE_S = 5` (a result younger than this is reused), `VIEWER_LEASE_S = 60`.
- `Overview(deps, *, clock=time.monotonic, wall=time.time, sleep=time.sleep, spawn=None,
  host_deadline_s=None)`: `deps` is what `tools.Deps` is (`hermes.state`, `registry_path`,
  `remote(alias)`). `clock` is for reuse and lease, `wall` (seconds) for ages and timestamps, `sleep`
  for the poll loop, `spawn(fn)` starts `fn` in the background (default: a daemon thread);
  `host_deadline_s=None` reads `HOST_DEADLINE_S` at call time.
- `ov.snapshot(*, host=None, entry=None, force=False) -> dict`:
  `{"status": "ok", "generatedAt": <wall ms>, "hosts": [row, ...]}`, one row per host of the registry in
  registry order (only `host`, or only the host of `entry` and that entry's sessions, when given).
  A reachable row: `{"host", "reachable": True, "error": None, "lastGoodAt": <ms>, "sessions": [...]}`;
  an unreachable one (raise, deadline): `{"host", "reachable": False, "error": <text>,
  "lastGoodAt": <ms of the last good answer of that host in this process, else None>, "sessions": []}`.
  All hosts are asked at the same time, each with its own deadline; a host past it is unreachable.
  A session: exactly the keys of `SESSION_KEYS` below; `kind` is always "claude", `folder` is the
  session's cwd, `ageS` is whole seconds since `startedAt` (never negative, None without `startedAt`),
  `tracking` is `watcher.tracking(deps.hermes.state, host, id)` read when the answer is built (so a
  reused listing shows a follow at once).
- `sessions.SessionInfo.started_at` (epoch ms, int or None) is filled by `parse_agents` from `startedAt`.
- `ov.touch()` is a GET (starts a lease), `ov.viewer_open()` / `ov.viewer_close()` count socket viewers,
  `ov.wanted()` is "a viewer is connected, or the last touch is younger than `VIEWER_LEASE_S`",
  `ov.ensure_polling()` calls `spawn(ov.poll_loop)` unless a loop runs (`touch` and `viewer_open` call
  it; `snapshot` does not), `ov.poll_loop()` is `while wanted(): snapshot(force=True); sleep(TICK_S)` and
  clears the "runs" flag when it returns. `ov.invalidate()` forgets the reusable results. `ov.seq` counts
  the changes of what a page shows (not `generatedAt`, not `ageS`); `ov.latest() -> (seq, payload)` is the
  last snapshot built.
- `overview.for_deps(deps) -> Overview`: the one Overview of that `registry_path` in this process (the
  tools, the page and the command share its reusable results); `overview.reset()` forgets all of them
  (tests/conftest.py calls it around every test).
"""
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from claude_code_sessions import remote as remote_mod
from claude_code_sessions import sessions, watcher
from claude_code_sessions.remote import Completed, Remote
from claude_code_sessions.sessions import SessionError, SessionInfo

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "agents.json"

REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
  box2:
    search_roots: ["~/dev"]
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: Pflegt die Distribution Alpha
  tilde:
    host: box1
    path: ~/dev/tilde
    description: Liegt unter dem Home
  gamma:
    host: box2
    path: /srv/dev/gamma
    description: Raeumt das Labor auf
"""

SESSION_KEYS = {"id", "name", "host", "folder", "entry", "state", "status", "waitingFor", "startedAt", "ageS",
                "tracking", "sessionId", "kind"}
WALL0 = 1796700125.0          # "now" of the fake wall clock: S_A (startedAt 1796700000000) is 125 s old
UUID_A = "6f0c1d2e-3a4b-4c5d-8e9f-0a1b2c3d4e5f"
UUID_X = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"
def info(**fields):
    """A SessionInfo; `started_at` is set after the construction, so that a package without the field yet
    fails the tests that need it, not this module's import."""
    started = fields.pop("started_at", None)
    made = SessionInfo(**fields)
    made.started_at = started
    return made


S_A = info(id="3f9a1c20", session_id=UUID_A, cwd="/srv/dev/alpha", kind="background", name="hermes-alpha-1a2b",
           state="working", status="busy", started_at=1796700000000)
S_OUT = info(id="c07be455", session_id=UUID_X, cwd="/srv/scratch", kind="interactive", name="scratch",
             state="blocked", status="idle", waiting_for="permission prompt", started_at=1796700100000)
S_TILDE = info(id="5be0d7f3", session_id=None, cwd="/home/tester/dev/tilde", kind="background", name="t",
               state="done")
S_G = info(id="9d42e8a1", session_id=None, cwd="/srv/dev/gamma", kind="background", name="g", state="working",
           started_at=1796700120000)


def overview_mod():
    from claude_code_sessions import overview

    return overview


class Clock:
    """The injected monotonic clock; `sleep` moves it and can call a hook (a viewer leaving)."""

    def __init__(self):
        self.t = 1000.0
        self.slept = []
        self.on_sleep = None

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds
        if self.on_sleep is not None:
            self.on_sleep(len(self.slept))

    def wall(self):
        return WALL0 + (self.t - 1000.0)


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class World:
    """What the fakes answer and what they were asked."""

    def __init__(self):
        self.answers = {"box1": [S_A, S_OUT], "box2": [S_G]}   # host -> list | Exception | callable(remote)
        self.asked = {}
        self.tracked = {}                                      # (host, id) -> own | followed
        self.tracking_calls = []
        self.release = threading.Event()                       # lets a hanging fake go at the end


@pytest.fixture
def world(monkeypatch):
    w = World()

    def list_sessions(remote):
        w.asked[remote.host] = w.asked.get(remote.host, 0) + 1
        found = w.answers[remote.host]
        if callable(found):
            return found(remote)
        if isinstance(found, Exception):
            raise found
        return list(found)

    def tracking(state, host, short_id):
        w.tracking_calls.append((state, host, short_id))
        return w.tracked.get((host, short_id), "foreign")

    def run(remote, argv, **kwargs):
        """The one host call left: the real folders of the entries (k156). None of them resolves."""
        assert argv[:2] == ["bash", "-c"] and argv[3] == "_", argv
        return Completed(0, "\0" * len(argv[4:]), "")

    monkeypatch.setattr(remote_mod, "run", run)
    monkeypatch.setattr(sessions, "list_sessions", list_sessions)
    monkeypatch.setattr(sessions, "remote_home", lambda remote: "/home/tester")
    monkeypatch.setattr(watcher, "tracking", tracking)
    yield w
    w.release.set()


@pytest.fixture
def parts(tmp_path, world):
    """(overview module, clock, deps, spawned): the Overview is built by `make`."""
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(REGISTRY, encoding="utf-8")
    deps = SimpleNamespace(hermes=SimpleNamespace(state=Store()), registry_path=path,
                           remote=lambda alias: Remote(host=alias))
    clock = Clock()
    spawned = []

    def make(**kw):
        return overview_mod().Overview(deps, clock=clock, wall=clock.wall, sleep=clock.sleep,
                                       spawn=spawned.append, **kw)

    return SimpleNamespace(make=make, clock=clock, deps=deps, spawned=spawned, world=world)


def rows(out):
    return {row["host"]: row for row in out["hosts"]}


# --- what sessions carries -----------------------------------------------------------------


def test_parse_agents_keeps_started_at():
    listing = sessions.parse_agents(FIXTURE.read_text(encoding="utf-8"))
    assert listing[0].started_at == 1796700000000
    assert all(isinstance(i.started_at, int) for i in listing)
    assert sessions.parse_agents(json.dumps([{"id": "3f9a1c20"}]))[0].started_at is None


# --- the answer ----------------------------------------------------------------------------


def test_each_session_carries_the_fields_of_the_page(parts):
    parts.world.tracked[("box1", S_A.id)] = "own"
    out = parts.make().snapshot()
    assert out["status"] == "ok" and out["generatedAt"] == int(WALL0 * 1000)
    assert [r["host"] for r in out["hosts"]] == ["box1", "box2"], "registry order"
    box1 = rows(out)["box1"]
    assert box1["reachable"] is True and box1["error"] is None and box1["lastGoodAt"] == int(WALL0 * 1000)
    found = {s["id"]: s for s in box1["sessions"]}
    assert found[S_A.id] == {
        "id": S_A.id, "name": "hermes-alpha-1a2b", "host": "box1", "folder": "/srv/dev/alpha",
        "entry": "alpha", "state": "working", "status": "busy", "waitingFor": None,
        "startedAt": 1796700000000, "ageS": 125, "tracking": "own", "sessionId": UUID_A, "kind": "claude"}
    assert found[S_OUT.id]["entry"] is None, "a session outside every entry is shown, unassigned"
    assert found[S_OUT.id]["waitingFor"] == "permission prompt"
    assert found[S_OUT.id]["tracking"] == "foreign"
    assert all(set(s) == SESSION_KEYS for r in out["hosts"] for s in r["sessions"])
    json.dumps(out)  # the page and the socket carry it as JSON


def test_a_session_without_start_time_has_no_age_and_a_future_start_has_none_negative(parts):
    parts.world.answers["box1"] = [S_TILDE, info(id="aaaaaaaa", cwd="/x", started_at=1796700999000)]
    found = {s["id"]: s for s in rows(parts.make().snapshot())["box1"]["sessions"]}
    assert found[S_TILDE.id]["startedAt"] is None and found[S_TILDE.id]["ageS"] is None
    assert found["aaaaaaaa"]["ageS"] == 0


def test_a_tilde_entry_is_found_through_the_hosts_home(parts):
    parts.world.answers["box1"] = [S_TILDE]
    [only] = rows(parts.make().snapshot())["box1"]["sessions"]
    assert only["entry"] == "tilde"


def test_tracking_comes_from_the_watcher_with_the_state_the_host_and_the_id(parts):
    parts.world.tracked[("box1", S_OUT.id)] = "followed"
    found = {s["id"]: s["tracking"] for s in rows(parts.make().snapshot())["box1"]["sessions"]}
    assert found == {S_A.id: "foreign", S_OUT.id: "followed"}
    assert (parts.deps.hermes.state, "box1", S_OUT.id) in parts.world.tracking_calls


def test_snapshot_for_one_host_asks_only_that_host(parts):
    out = parts.make().snapshot(host="box2")
    assert [r["host"] for r in out["hosts"]] == ["box2"]
    assert parts.world.asked == {"box2": 1}


def test_snapshot_for_one_entry_asks_its_host_and_shows_its_sessions_only(parts):
    out = parts.make().snapshot(entry="alpha")
    assert [r["host"] for r in out["hosts"]] == ["box1"]
    assert [s["id"] for s in out["hosts"][0]["sessions"]] == [S_A.id]
    assert parts.world.asked == {"box1": 1}


# --- hosts that do not answer --------------------------------------------------------------


def test_every_host_is_asked_at_the_same_time(parts):
    both = threading.Barrier(2, timeout=5)   # passes only when both hosts are inside their query together

    def meet(remote):
        both.wait()
        return [S_A] if remote.host == "box1" else [S_G]

    parts.world.answers["box1"] = parts.world.answers["box2"] = meet
    out = parts.make().snapshot()
    assert [r["reachable"] for r in out["hosts"]] == [True, True], out


def test_a_host_that_hangs_is_unreachable_and_does_not_hold_up_the_others(parts):
    first = parts.make(host_deadline_s=0.3)
    assert all(r["reachable"] for r in first.snapshot()["hosts"])
    good_at = int(WALL0 * 1000)
    parts.clock.t += 100           # past the reuse window; the hang starts now
    parts.world.answers["box1"] = lambda remote: (parts.world.release.wait(30), [])[1]
    started = time.monotonic()
    out = first.snapshot()
    elapsed = time.monotonic() - started
    assert elapsed < 5, "the hang held the snapshot for %.1f s" % elapsed
    box1, box2 = rows(out)["box1"], rows(out)["box2"]
    assert box1["reachable"] is False and box1["error"] and box1["sessions"] == []
    assert box1["lastGoodAt"] == good_at, "the time of its last good answer"
    assert box2["reachable"] is True and [s["id"] for s in box2["sessions"]] == [S_G.id]


def test_a_host_that_never_answered_has_no_last_good_time(parts):
    parts.world.answers["box1"] = lambda remote: (parts.world.release.wait(30), [])[1]
    box1 = rows(parts.make(host_deadline_s=0.3).snapshot())["box1"]
    assert box1["reachable"] is False and box1["lastGoodAt"] is None


def test_the_deadline_is_the_module_constant_when_none_is_given(parts, monkeypatch):
    monkeypatch.setattr(overview_mod(), "HOST_DEADLINE_S", 0.3)
    parts.world.answers["box1"] = lambda remote: (parts.world.release.wait(30), [])[1]
    started = time.monotonic()
    assert rows(parts.make().snapshot())["box1"]["reachable"] is False
    assert time.monotonic() - started < 5


def test_a_host_that_errors_shows_the_error_and_the_time_of_its_last_good_answer(parts):
    ov = parts.make()
    ov.snapshot()
    good_at = int(WALL0 * 1000)
    parts.clock.t += 30
    parts.world.answers["box2"] = SessionError("claude agents --json failed on box2: boom")
    out = ov.snapshot()
    box2 = rows(out)["box2"]
    assert box2["reachable"] is False and "boom" in box2["error"]
    assert box2["lastGoodAt"] == good_at and box2["sessions"] == []
    assert rows(out)["box1"]["reachable"] is True
    parts.clock.t += 30
    parts.world.answers["box2"] = [S_G]
    again = rows(ov.snapshot())["box2"]
    assert again["reachable"] is True and again["error"] is None and again["lastGoodAt"] == int(parts.clock.wall() * 1000)


def test_a_failing_import_of_tools_ends_the_query_with_an_error_for_that_host(parts, monkeypatch):
    """A plugin reload can make `from . import tools` fail on the query's thread: the host is reported at
    once, not after the deadline, and is asked again afterwards."""
    import claude_code_sessions
    from claude_code_sessions import tools  # noqa: F401 - loaded, so that the undo restores it

    ov = parts.make(host_deadline_s=10)
    with monkeypatch.context() as reload:
        reload.setitem(sys.modules, "claude_code_sessions.tools", None)
        reload.delattr(claude_code_sessions, "tools")
        started = time.monotonic()
        box1 = rows(ov.snapshot(host="box1"))["box1"]
        elapsed = time.monotonic() - started
    assert elapsed < 5, "the query hung for %.1f s, to the deadline" % elapsed
    assert box1["reachable"] is False and "claude_code_sessions.tools" in box1["error"], box1
    assert rows(ov.snapshot(host="box1", force=True))["box1"]["reachable"] is True


# --- reuse ---------------------------------------------------------------------------------


def test_a_result_younger_than_5_s_is_reused_and_an_older_one_asked_again(parts):
    ov = parts.make()
    ov.snapshot()
    parts.clock.t += 4.9
    ov.snapshot()
    assert parts.world.asked == {"box1": 1, "box2": 1}
    parts.clock.t += 0.1
    ov.snapshot()
    assert parts.world.asked == {"box1": 2, "box2": 2}


def test_force_and_invalidate_ask_again(parts):
    ov = parts.make()
    ov.snapshot()
    ov.snapshot(force=True)
    assert parts.world.asked["box1"] == 2
    ov.invalidate()
    ov.snapshot()
    assert parts.world.asked["box1"] == 3


def test_an_answer_still_in_flight_when_invalidate_ran_is_not_reused(parts):
    """Poll asks box1, the host drops a session, `stop` invalidates, the old question finishes: its stale
    answer goes to its own caller, but the next snapshot asks the host again."""
    w = parts.world
    started, gate = threading.Event(), threading.Event()

    def slow_then_stale(remote):
        started.set()
        assert gate.wait(10), "the test never let the in-flight query go"
        return [S_A, S_OUT]   # what the host said before the session was stopped

    w.answers["box1"] = slow_then_stale
    ov = parts.make()
    got = {}
    poll = threading.Thread(target=lambda: got.update(out=ov.snapshot(force=True)), daemon=True)
    poll.start()
    try:
        assert started.wait(5), "the poll never asked box1"
        w.answers["box1"] = [S_A]   # the host dropped S_OUT meanwhile
        ov.invalidate()             # what stop/remove do
    finally:
        gate.set()
    poll.join(5)
    assert not poll.is_alive()
    assert {s["id"] for s in rows(got["out"])["box1"]["sessions"]} == {S_A.id, S_OUT.id}, \
        "the caller of the in-flight query gets its own answer"
    asked_before = w.asked["box1"]
    after = ov.snapshot()
    assert {s["id"] for s in rows(after)["box1"]["sessions"]} == {S_A.id}, "the stopped session is shown from a stale answer"
    assert w.asked["box1"] == asked_before + 1, "box1 was not asked again after invalidate()"


def test_a_reused_listing_still_shows_a_follow_made_since(parts):
    ov = parts.make()
    assert rows(ov.snapshot())["box1"]["sessions"][0]["tracking"] == "foreign"
    parts.world.tracked[("box1", S_A.id)] = "followed"
    parts.clock.t += 1
    again = {s["id"]: s for s in rows(ov.snapshot())["box1"]["sessions"]}
    assert again[S_A.id]["tracking"] == "followed" and parts.world.asked["box1"] == 1


def test_a_reused_listing_has_the_age_of_now(parts):
    ov = parts.make()
    ov.snapshot()
    parts.clock.t += 3
    assert rows(ov.snapshot())["box1"]["sessions"][0]["ageS"] == 128


def test_for_deps_gives_one_overview_per_registry_and_reset_forgets_it(parts):
    mod = overview_mod()
    first = mod.for_deps(parts.deps)
    assert mod.for_deps(parts.deps) is first
    other = SimpleNamespace(hermes=parts.deps.hermes, registry_path=parts.deps.registry_path.with_name("other.yaml"),
                            remote=parts.deps.remote)
    assert mod.for_deps(other) is not first
    mod.reset()
    assert mod.for_deps(parts.deps) is not first


def test_seq_counts_changes_of_what_a_page_shows_not_the_passing_of_time(parts):
    ov = parts.make()
    ov.snapshot()
    seq, payload = ov.latest()
    parts.clock.t += 20
    ov.snapshot(force=True)
    assert ov.latest()[0] == seq, "only generatedAt and ageS moved"
    parts.world.answers["box1"] = [S_A, info(**{**S_OUT.__dict__, "state": "done", "waiting_for": None})]
    ov.snapshot(force=True)
    seq2, payload2 = ov.latest()
    assert seq2 > seq and payload2 != payload
    parts.world.answers["box2"] = SessionError("down")
    ov.snapshot(force=True)
    assert ov.latest()[0] > seq2, "a host going dark is a change"


# --- who is looking: the viewer lease ------------------------------------------------------


def test_nobody_looking_costs_nothing(parts):
    ov = parts.make()
    assert ov.wanted() is False
    ov.poll_loop()
    assert parts.world.asked == {} and parts.clock.slept == []
    ov.snapshot()   # a `list` call asks, but starts no poll and takes no lease
    assert parts.spawned == [] and ov.wanted() is False


def test_a_get_keeps_the_poll_going_for_60_s_in_ticks_of_10_s_then_it_stops_by_itself(parts):
    ov = parts.make()
    ov.touch()
    assert len(parts.spawned) == 1, "a GET starts the background poll"
    ov.poll_loop()
    assert parts.clock.slept == [10] * 6, "ticks at 0, 10 ... 50 s; at 60 s the last GET is no longer younger"
    assert parts.world.asked == {"box1": 6, "box2": 6}
    assert ov.wanted() is False


def test_the_lease_of_a_get_ends_exactly_when_it_is_no_longer_younger_than_60_s(parts):
    ov = parts.make()
    ov.touch()
    parts.clock.t += 59.9
    assert ov.wanted() is True
    parts.clock.t += 0.1
    assert ov.wanted() is False


def test_a_socket_viewer_keeps_the_poll_going_without_any_get_until_it_leaves(parts):
    ov = parts.make()
    ov.viewer_open()
    assert len(parts.spawned) == 1
    parts.clock.on_sleep = lambda n: ov.viewer_close() if n == 8 else None
    ov.poll_loop()
    assert parts.clock.slept == [10] * 8, "80 s with a socket: no lease runs out"
    assert parts.world.asked["box1"] == 8 and ov.wanted() is False


def test_viewers_are_counted(parts):
    ov = parts.make()
    ov.viewer_open()
    ov.viewer_open()
    ov.viewer_close()
    assert ov.wanted() is True
    ov.viewer_close()
    assert ov.wanted() is False


def test_one_poll_loop_at_a_time_and_a_new_one_after_it_ended(parts):
    ov = parts.make()
    ov.touch()
    ov.touch()
    ov.viewer_open()
    assert len(parts.spawned) == 1
    ov.viewer_close()
    ov.poll_loop()           # ends: the lease of the GET runs out
    parts.clock.t += 1
    ov.touch()
    assert len(parts.spawned) == 2

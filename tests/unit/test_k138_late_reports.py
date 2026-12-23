"""k138: no late report about a session that is gone, and no spool read nobody needs.

- A session stopped or removed through the plugin while a watcher pass runs is not reported by that pass;
  its open `stuck` and `asks` events leave the inbox, the others stay. Under the same id it is reported again.
- A stop outside the plugin: a `stuck` or `asks` report whose listing is older than `watcher.FRESH_S` lists
  once more and is dropped unless the session still shows it; a listing that fails lets it through.
- A host with only followed sessions reads the spool once per listing (their requests are never answered
  here), and again before it reports a question of one.

No ssh, no model: the fake host of test_watcher. Passes are driven directly (`_list`, `_requests`) or by
`run` for a counted number of passes, not for a length of time.
"""
import asyncio
from dataclasses import replace

import pytest

from claude_code_sessions import permissions, sessions, transcript, watcher
from test_watcher import (A_BLOCKED, A_DONE, A_FAILED, A_WORK, HOST, MCP_DIALOG, REMOTE, STUCK, TIMEOUT,  # noqa: F401
                          FakeHermes, events, followed_by_hand, machine, request, track)

# blocked + idle without waitingFor is a plain-text question (k56); with waitingFor, a followed one hangs
A_ASKS = replace(A_WORK, state="blocked", status="idle", waiting_for=None)
A_DIALOG = replace(A_BLOCKED, waiting_for="dialog open")


@pytest.fixture(autouse=True)
def reply(monkeypatch):
    monkeypatch.setattr(transcript, "read_result", lambda *a, **k: ["really?"])


def stop(hermes):
    """What `claude_sessions stop` and `remove` tell the watcher."""
    watcher.discard_doubts(hermes.state, HOST, A_WORK.id)


def new(wake_ok=True, followed=False):
    """A watcher that lists on every pass, with one tracked session."""
    hermes = FakeHermes(wake_ok=wake_ok)
    (followed_by_hand if followed else track)(hermes)
    w = watcher.Watcher(hermes, REMOTE, poll_s=0, sessions_s=0)
    w._pending = set()   # as after an earlier read of an empty spool: a question is not held back
    return hermes, w


def step(w, n=1):
    """`n` times one listing and one read of the spool."""
    async def go():
        for _ in range(n):
            await w._list()
            await w._requests()
    asyncio.run(go())


def run_passes(w, n, before=None):
    """`w.run()` for `n` passes; `before(k)` is called after pass k, ahead of the next one."""
    async def go():
        done = []
        task = asyncio.ensure_future(w.run())
        real = w._check_messengers   # the last step of a pass

        async def counted():
            await real()
            done.append(1)
            if len(done) == n:
                task.cancel()
            elif before:
                before(len(done))
        w._check_messengers = counted
        await asyncio.wait([task], timeout=TIMEOUT)
        assert len(done) == n, "the watcher made %d of %d passes" % (len(done), n)
    asyncio.run(go())


def during(monkeypatch, module, name, action, nth=1):
    """Run `action` inside the nth call of module.name, after it did its work."""
    real, calls = getattr(module, name), []

    def inside(*a, **k):
        calls.append(1)
        out = real(*a, **k)
        if len(calls) == nth:
            action()
        return out
    monkeypatch.setattr(module, name, inside)
    return calls


def told(hermes):
    return len(hermes.woken) + len(events(hermes))


# --- stopped or removed through the plugin, during a pass --------------------------------------------

# case -> (listed, the call the stop falls into, which one of them, listings until the report is due)
CASES = {
    "stuck_logs": (STUCK, sessions, "read_logs", 1, 1),
    "asks_reply": (A_ASKS, transcript, "read_result", 1, 1),
    "failed_reply": (A_FAILED, transcript, "read_result", 1, 1),
    "finished_listing": (A_DONE, sessions, "list_sessions", 1, 1),
    "hang_spool": (A_BLOCKED, permissions, "pending", 2, 2),
}


@pytest.mark.parametrize("wake_ok", [True, False], ids=["wake", "inbox"])
@pytest.mark.parametrize("stopped", [True, False], ids=["stopped", "not_stopped"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_stop_during_the_pass_silences_its_report(machine, monkeypatch, case, stopped, wake_ok):
    listed, module, name, nth, passes = CASES[case]
    hermes, w = new(wake_ok)
    machine([[listed]], logs={A_WORK.id: MCP_DIALOG if case == "stuck_logs" else "working"})
    calls = during(monkeypatch, module, name, (lambda: stop(hermes)) if stopped else (lambda: None), nth)

    step(w, passes)

    assert len(calls) >= nth, "the call the stop belongs into never ran: the test proves nothing"
    if stopped:
        assert told(hermes) == 0, (hermes.woken, events(hermes))
    else:   # the counterpart that keeps the line above honest
        assert (len(hermes.woken), len(events(hermes))) == (1, 0 if wake_ok else 1)


def test_a_stop_between_the_listing_and_the_spool_read_silences_the_hang_of_that_pass(machine):
    """The whole pass of `run` notes stops, not only each of its two steps."""
    hermes, w = new()
    machine([[A_BLOCKED]])
    real, listings = w._list, []

    async def listed():
        out = await real()
        listings.append(1)
        if len(listings) == 2:  # the second sighting: the hang is due at this pass's spool read
            stop(hermes)
        return out
    w._list = listed

    run_passes(w, 2)

    assert told(hermes) == 0, (hermes.woken, events(hermes))
    assert not [h for h, _ in watcher._passes.values() if h == HOST], "a pass was left registered"


def test_a_stop_while_the_conversation_is_not_woken_leaves_no_event(machine, monkeypatch):
    hermes, w = new(wake_ok=False)
    machine([[A_DONE]])
    calls = during(monkeypatch, hermes, "wake", lambda: stop(hermes))
    step(w)
    assert calls and events(hermes) == []


def test_a_stop_of_another_session_or_host_keeps_the_report(machine, monkeypatch):
    hermes, w = new()
    machine([[A_DONE]])

    def others():
        watcher.discard_doubts(hermes.state, HOST, "ffffffff")
        watcher.discard_doubts(hermes.state, "box2", A_WORK.id)
    during(monkeypatch, sessions, "list_sessions", others)
    step(w)
    assert len(hermes.woken) == 1


def test_a_stop_removes_open_stuck_and_asks_events_and_keeps_the_others():
    hermes = FakeHermes()
    for kind in ("doubt", "stuck", "asks", "finished", "reply", "no_reply", "error"):
        watcher._add_event(hermes.state, kind, HOST, A_WORK.id, "t")
    watcher._add_event(hermes.state, "asks", HOST, "ffffffff", "t")
    watcher._add_event(hermes.state, "stuck", "box2", A_WORK.id, "t")

    stop(hermes)

    assert [(e["kind"], e["host"], e["session"]) for e in events(hermes)] == [
        (k, HOST, A_WORK.id) for k in ("finished", "reply", "no_reply", "error")] + [
        ("asks", HOST, "ffffffff"), ("stuck", "box2", A_WORK.id)]


# A hang stopped after its report and started again with no listing in between stays silent: that memory is
# the watcher's, not the record's. Not a case here.
@pytest.mark.parametrize("case,when", [("stuck_logs", "in_pass"), ("asks_reply", "in_pass"), ("hang_spool", "in_pass"),
                                       ("stuck_logs", "after_report"), ("asks_reply", "after_report")])
def test_the_same_id_started_again_reports_in_a_later_pass(machine, monkeypatch, case, when):
    """No listing in between shows it gone, and its record stays."""
    listed, module, name, nth, passes = CASES[case]
    hermes, w = new(wake_ok=False)
    machine([[listed]], logs={A_WORK.id: MCP_DIALOG if case == "stuck_logs" else "working"})
    if when == "in_pass":
        during(monkeypatch, module, name, lambda: stop(hermes), nth)

    step(w, passes)
    if when == "after_report":
        assert len(events(hermes)) == 1
        stop(hermes)
    assert events(hermes) == []

    step(w, 2)
    assert len(events(hermes)) == 1


# --- stopped outside the plugin: the listing behind a report is stale ---------------------------------

# case -> (listed until the report is due, followed, listings until then)
OUTSIDE = {"stuck_logs": (STUCK, False, 1), "asks_reply": (A_ASKS, False, 1), "hang_spool": (A_BLOCKED, False, 2),
           "followed_hang": (A_DIALOG, True, 2)}


def outside(machine, monkeypatch, case, *after):
    """Every listing counts as stale. The report is due after the case's listings; the check before it gets
    `after[0]`, later listings the rest of `after`."""
    listed, followed, passes = OUTSIDE[case]
    hermes, w = new(followed=followed)
    host = machine([[listed]] * passes + list(after),
                   logs={A_WORK.id: MCP_DIALOG if case == "stuck_logs" else "working"})
    monkeypatch.setattr(watcher, "FRESH_S", 0)
    step(w, passes)
    return hermes, host, w, passes


@pytest.mark.parametrize("now", [[], [A_WORK]], ids=["gone", "works"])
@pytest.mark.parametrize("case", sorted(OUTSIDE))
def test_a_stale_report_is_listed_again_and_dropped_when_the_host_shows_otherwise(machine, monkeypatch, case, now):
    hermes, host, _w, passes = outside(machine, monkeypatch, case, now)
    assert told(hermes) == 0, (hermes.woken, events(hermes))
    assert host.list_calls == passes + 1


@pytest.mark.parametrize("fails", [False, True], ids=["still_true", "listing_fails"])
@pytest.mark.parametrize("case", sorted(OUTSIDE))
def test_a_stale_report_goes_out_when_it_still_holds_or_cannot_be_checked(machine, monkeypatch, case, fails):
    now = sessions.SessionError("down") if fails else [OUTSIDE[case][0]]
    hermes, host, _w, passes = outside(machine, monkeypatch, case, now)
    assert len(hermes.woken) == 1
    assert host.list_calls == passes + 1


@pytest.mark.parametrize("case", sorted(OUTSIDE))
def test_a_dropped_report_counts_as_not_made(machine, monkeypatch, case):
    """Only the check saw the session otherwise; no regular listing did. It is reported when it is due again."""
    listed = [OUTSIDE[case][0]]
    hermes, _host, w, passes = outside(machine, monkeypatch, case, [], listed)
    assert told(hermes) == 0
    step(w, passes)
    assert len(hermes.woken) == 1, (hermes.woken, events(hermes))


def test_a_fresh_report_costs_no_listing(machine):
    hermes, w = new()
    host = machine([[A_ASKS]])
    step(w)
    assert len(hermes.woken) == 1 and host.list_calls == 1


# --- hosts with only followed sessions ----------------------------------------------------------------

def listing_at(w, *passes):
    """For `run_passes`: a listing is due again after the passes `passes`."""
    def before(done):
        if done in passes:
            w._listed_at = float("-inf")
    return before


@pytest.mark.parametrize("own_finished", [False, True], ids=["followed_only", "beside_a_finished_own_one"])
def test_a_followed_only_host_reads_the_spool_once_per_listing(machine, own_finished):
    hermes = FakeHermes()
    followed_by_hand(hermes)
    listed = [A_WORK]
    if own_finished:
        track(hermes, session_id="ffffffff")
        records = hermes.state.get(watcher._SESSIONS_KEY, None)
        records[HOST]["ffffffff"]["working"] = False
        hermes.state.set(watcher._SESSIONS_KEY, records)
        listed.append(replace(A_DONE, id="ffffffff", session_id=None))
    host = machine([listed])
    w = watcher.Watcher(hermes, REMOTE, poll_s=0, sessions_s=3600)

    run_passes(w, 12, before=listing_at(w, 4, 8))

    assert host.calls == ["list", "pending"] * 3


def test_the_hang_of_a_followed_session_still_comes_after_two_listings(machine):
    hermes = FakeHermes()
    followed_by_hand(hermes)
    host = machine([[A_DIALOG]])
    w = watcher.Watcher(hermes, REMOTE, poll_s=0, sessions_s=3600)
    due = listing_at(w, 5)
    reported = []   # how many reports there were after each pass but the last

    def before(done):
        reported.append(told(hermes))
        due(done)

    run_passes(w, 10, before=before)

    assert reported == [0] * 5 + [1] * 4, reported
    assert told(hermes) == 1
    assert host.calls == ["list", "pending"] * 2


def test_a_followed_question_is_not_held_back_by_an_old_read_of_the_spool(machine):
    """Its permission request was there after the last listing and is gone when it asks."""
    hermes, w = new(followed=True)
    host = machine([[A_WORK], [A_ASKS]], requests=[request()])
    step(w)
    host.requests.clear()
    asyncio.run(w._list())
    assert len(hermes.woken) == 1


def test_a_followed_question_waits_while_its_request_is_in_the_spool_now(machine):
    """Asked since the last read of the spool: the watcher reads it again before it reports the question."""
    hermes, w = new(followed=True)
    host = machine([[A_WORK], [A_ASKS]])
    step(w)
    host.add_request(request())
    asyncio.run(w._list())
    assert hermes.woken == [] and events(hermes) == []

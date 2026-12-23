"""Card k137: the watcher reports a stalled session and sends check-ins (architecture 6.13).

On the k138 stand-in machine with a fake ssh. Transcript ages are told by the timestamps of the written lines,
check-ins by the fake clock `watcher._wall`; where the watcher's own clock matters it is faked too. Nothing waits
in real time but the one test of a hanging read."""
import asyncio
import os
import time
import types
from dataclasses import replace

import pytest

from claude_code_sessions import activity, here, remote, sessions, watcher
from claude_code_sessions.registry import Entry

from fakes import posix_only
from k137_lines import call, dump, result, said, stamp, user
from k138_world import UUID, State, agent, passes, watching, world  # noqa: F401

pytestmark = posix_only("the stand-in machine is a posix one")

H, S = "localhost", "11111111"


@pytest.fixture(autouse=True)
def over_ssh(world, monkeypatch):
    """No proof for a read without ssh (k138): every read goes through the fake ssh, where it is counted."""
    monkeypatch.setattr(here, "_spawn", lambda fn: None)


@pytest.fixture
def wall(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr(watcher, "_wall", lambda: now[0])
    return now


def fast(monkeypatch):
    """Five seconds of the watcher's clock per pass."""
    t = [1000.0]

    async def nap(_):
        t[0] += 5
        await asyncio.sleep(0)

    monkeypatch.setattr(watcher, "time", types.SimpleNamespace(monotonic=lambda: t[0], time=time.time))
    monkeypatch.setattr(watcher, "asyncio", types.SimpleNamespace(sleep=nap, to_thread=asyncio.to_thread))


def write(world, *lines):
    folder = world.home / ".claude/projects/-x"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (UUID + ".jsonl")).write_text("".join(dump(line) + "\n" for line in lines))
    return folder


def start(world, followed=False):
    """A watcher that reads the transcripts in every pass."""
    return watching(world, followed=followed, sessions_s=0)


def record(hermes):
    return watcher._tracked(hermes.state, H).get(S)


def check(hermes, minutes, repeat=False, origin="c"):
    return watcher.set_check_in(hermes.state, H, S, minutes=minutes, repeat=repeat, origin=origin)


# --- stalls ------------------------------------------------------------------------------------

STALLS = {"model": ([user("go", 0)], 10, "Claude owes the next step"),
          "tool": ([call("t", "Bash", {"command": "make test"}, 0)], 30, "may be normal work"),
          "ended": ([said("ok", 0)], 30, "background work may still run")}


@pytest.mark.parametrize("phase", list(STALLS))
@pytest.mark.parametrize("followed", [False, True], ids=["own", "followed"])
def test_a_stall_is_reported_once_and_again_after_a_newer_line(world, phase, followed):
    lines, limit, words = STALLS[phase]

    def quiet_for(minutes):
        write(world, *[{**line, "timestamp": stamp(minutes * 60)} for line in lines])

    quiet_for(limit - 2)
    hermes, w = start(world, followed)
    passes(w, 4)
    assert hermes.woken == []
    quiet_for(limit + 1)
    passes(w, 1)
    assert hermes.woken == []                 # seen once: not yet
    passes(w, 3)
    [text] = hermes.woken
    assert words in text and "%d min" % (limit + 1) in text and "not an instruction" in text
    assert ("followed, not started" in text) == followed
    assert ("> Bash: make test" in text) == (phase == "tool")
    again = watcher.Watcher(hermes, world.remote(), poll_s=0, sessions_s=0)   # a restart
    passes(again, 4)
    assert len(hermes.woken) == 1
    quiet_for(limit + 2)                      # a newer line than the reported one, too old as well
    passes(again, 4)
    assert len(hermes.woken) == 2


def test_a_subagents_line_is_progress(world):
    folder = write(world, call("t", "Agent", {"description": "d"}, 7200))
    sub = folder / UUID / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-a.jsonl").write_text(dump(result("s", 60)) + "\n")
    hermes, w = start(world)
    passes(w, 4)
    assert hermes.woken == []


@pytest.mark.parametrize("more", [dict(state="blocked", status="idle"),
                                  dict(state="blocked", waitingFor="permission prompt"), dict(status="idle")],
                         ids=["asks", "waits", "idle"])
def test_only_a_session_at_work_stalls(world, more):
    write(world, user("go", 9000))
    world.agents(agent(**more))
    hermes, w = start(world)
    passes(w, 4)
    assert not [t for t in hermes.woken if "Claude owes" in t], hermes.woken


def test_a_finish_is_reported_and_no_stall(world):
    write(world, user("go", 9000))
    hermes, w = start(world)
    passes(w, 2)                              # quiet seen once
    world.agents(agent(state="done"))
    asyncio.run(w._list())
    [text] = hermes.woken
    assert "has finished" in text and "Claude owes" not in text


def test_a_stall_nobody_could_be_woken_for_waits_in_the_inbox_until_a_stop(world):
    write(world, user("go", 9000))
    hermes, w = start(world)
    hermes.wake = lambda *a: False
    passes(w, 4)
    assert [(e["kind"], e["session"]) for e in watcher.inbox(hermes.state)] == [("stalled", S)]
    assert record(hermes)["stalled"]
    watcher.discard_doubts(hermes.state, H, S)
    assert watcher.inbox(hermes.state) == [] and "stalled" not in record(hermes)


def test_no_state_write_in_a_quiet_pass(world):
    write(world, user("go", 5))
    hermes, w = start(world)
    passes(w, 2)
    written = []
    hermes.state.set = lambda key, value: written.append(key)
    passes(w, 3)
    assert written == []


# --- what it costs -----------------------------------------------------------------------------


@pytest.mark.parametrize("followed, per_minute", [(False, 12), (True, 1)], ids=["own", "followed"])
def test_starts_stay_and_the_transcripts_come_once_a_minute(world, monkeypatch, followed, per_minute):
    write(world, user("go", 5))
    hermes, w = watching(world, followed=followed)
    w.poll_s = 0
    fast(monkeypatch)
    passes(w, 36)                             # three minutes of the watcher's clock
    calls = world.ssh_calls()
    # no read in the first pass (nothing listed yet), then one per minute, inside the listing's call
    assert (len(calls), sum("subagents" in c for c in calls)) == (3 * per_minute, 2)


def test_with_an_open_messenger_the_transcripts_still_come_once_a_minute(world, monkeypatch):
    write(world, user("go", 5))
    hermes, w = watching(world)
    monkeypatch.setattr(w, "_open_messengers", lambda: [{"target": S}])

    async def nothing():
        pass

    w._check_messengers = nothing
    fast(monkeypatch)
    passes(w, 24)                             # a listing in every pass
    calls = world.ssh_calls()
    assert (len(calls), sum("subagents" in c for c in calls)) == (24, 2)


def test_after_a_hanging_read_the_transcripts_are_left_out_for_ten_minutes(world, monkeypatch, wall):
    write(world, user("go", 9000))
    hermes, w = start(world)
    passes(w, 1)
    real = remote.run
    monkeypatch.setattr(remote, "run", lambda r, argv, **kw: real(r, argv, **{**kw, "timeout": 1.0}))
    tail = world.home / "bin/tail"
    tail.write_text("#!/bin/sh\nexec sleep 3\n")
    os.chmod(tail, 0o755)
    world.request()
    world.log.write_text("")
    check(hermes, 5)
    passes(w, 1)
    assert [e["request_id"] for e in watcher.inbox(hermes.state)] == ["req1"]   # the requests are still answered
    began = w._listing_at
    wall[0] += 301
    passes(w, 1)
    assert w._listing_at > began                                                # and the sessions listed
    assert ["subagents" in c for c in world.ssh_calls()] == [True, False, False]
    assert "transcript not read" in hermes.woken[-1]                            # a due check-in goes out anyway
    assert 540 < w._unread_until - time.monotonic() <= 600
    tail.unlink()
    w._unread_until = w._asked_at = float("-inf")                               # the ten minutes are over
    world.log.write_text("")
    passes(w, 1)
    assert ["subagents" in c for c in world.ssh_calls()][0]


def test_a_read_without_ssh_sees_the_stall_too(world, monkeypatch):
    monkeypatch.setattr(here, "_spawn", lambda fn: fn())       # the proof runs, on the stand-in machine
    write(world, user("go", 9000))
    world.proven()
    hermes, w = start(world)
    passes(w, 4)
    assert len(hermes.woken) == 1 and "Claude owes" in hermes.woken[0]
    assert not [c for c in world.ssh_calls() if "subagents" in c]


# --- check-ins ---------------------------------------------------------------------------------


def test_one_check_in_goes_to_the_conversation_that_asked(world, wall):
    write(world, call("t", "Bash", {"command": "make"}, 60), result("q", 30, error=True))
    hermes, w = start(world)
    hermes.wake = lambda origin, text: hermes.woken.append((origin, text)) or True
    assert set(check(hermes, 5)) == {"next"}
    wall[0] += 299
    passes(w, 3)
    assert hermes.woken == []
    wall[0] += 2
    passes(w, 2)
    [(origin, text)] = hermes.woken
    assert origin == "c" and "only check-in" in text and "errors: 1" in text and "1 tool call running" in text
    assert "> Bash: make" in text and "not an instruction" in text
    assert "check_in" not in record(hermes)


def test_a_repeated_check_in_ends_after_twelve_hours(world, wall):
    write(world, user("x", 5))
    hermes, w = start(world)
    passes(w, 1)
    assert check(hermes, 300, True)["every_min"] == 300
    for _ in range(30):
        wall[0] += 1800
        passes(w, 1)
    first, last = hermes.woken
    assert "Next check-in in 300 min" in first and "Last check-in" in last
    assert "check_in" not in record(hermes)


def test_missed_check_ins_are_one_and_take_the_stall_in(world, wall):
    write(world, user("x", 5000))
    hermes, w = start(world)
    passes(w, 2)                              # quiet seen once
    check(hermes, 10, True)
    wall[0] += 3605                           # Hermes was away for six of them
    passes(w, 3)
    [text] = hermes.woken
    assert "Check-in:" in text and "may hang" in text and "Next check-in in 10 min" in text
    assert record(hermes)["stalled"]


def test_a_check_in_that_fell_due_while_hermes_was_down_comes_after_a_restart(world, wall):
    write(world, user("x", 5))
    hermes, _ = start(world)
    check(hermes, 5)
    wall[0] += 86400
    w = watcher.Watcher(hermes, world.remote(), poll_s=0, sessions_s=0)
    passes(w, 3)
    assert len(hermes.woken) == 1 and "errors: 0" in hermes.woken[0]


def test_a_finish_ends_the_check_ins_and_says_so(world, wall):
    write(world, user("x", 5))
    hermes, w = start(world)
    passes(w, 1)
    check(hermes, 5, True)
    world.agents(agent(state="done"))
    asyncio.run(w._list())
    [text] = hermes.woken
    assert "has finished" in text and "No more check-ins" in text and "check_in" not in record(hermes)


def test_a_session_gone_elsewhere_says_that_its_check_ins_ended(world, wall):
    write(world, user("x", 5))
    hermes, w = start(world)
    passes(w, 1)
    check(hermes, 5, True)
    world.agents(agent("22222222"))
    asyncio.run(w._list())
    [text] = hermes.woken
    assert "no longer listed" in text and "No more check-ins" in text and record(hermes) is None


@pytest.mark.parametrize("how", ["stop", "unfollow", "cancel"])
def test_stop_unfollow_and_cancel_end_the_check_ins_quietly(world, wall, how):
    write(world, user("x", 5))
    hermes, w = start(world, followed=how == "unfollow")
    passes(w, 1)
    check(hermes, 5, True)
    if how == "stop":
        watcher.discard_doubts(hermes.state, H, S)
    elif how == "unfollow":
        assert watcher.unfollow(hermes.state, H, S) == "unfollowed"
    else:
        assert watcher.cancel_check_in(hermes.state, H, S) is True
        assert watcher.cancel_check_in(hermes.state, H, S) is False
    wall[0] += 400
    passes(w, 3) if how != "unfollow" else asyncio.run(w._list())
    assert hermes.woken == [] and not (record(hermes) or {}).get("check_in")


def test_the_inbox_keeps_one_progress_event_per_session(world, wall):
    write(world, user("x", 9000))
    hermes, w = start(world)
    hermes.wake = lambda *a: False
    watcher._add_event(hermes.state, "doubt", H, S, "d")
    watcher._add_event(hermes.state, "check_in", H, "22222222", "other session")
    passes(w, 3)                              # a stall
    assert [e["kind"] for e in watcher.inbox(hermes.state)] == ["doubt", "check_in", "stalled"]
    check(hermes, 5, True)
    for _ in range(3):
        wall[0] += 300
        passes(w, 1)
    assert [(e["kind"], e["session"]) for e in watcher.inbox(hermes.state)] == [
        ("doubt", S), ("check_in", "22222222"), ("check_in", S)]


def test_a_progress_event_does_not_push_a_doubt_out_of_a_full_inbox():
    state = State()
    for i in range(watcher.MAX_EVENTS):
        watcher._add_event(state, "doubt", H, "%08d" % i, "d", request_id="r%d" % i)
    watcher._add_event(state, "stalled", H, "99999999", "s")
    assert [e["kind"] for e in watcher.inbox(state)] == ["doubt"] * watcher.MAX_EVENTS


def test_a_full_inbox_drops_the_oldest_progress_event_first_and_then_the_oldest():
    state = State()
    watcher._add_event(state, "finished", H, "oldest", "f")
    watcher._add_event(state, "stalled", H, "first", "s")
    watcher._add_event(state, "check_in", H, "second", "c")
    for i in range(watcher.MAX_EVENTS - 3):
        watcher._add_event(state, "doubt", H, "%08d" % i, "d", request_id="r%d" % i)
    seen = []
    for i in range(3):
        watcher._add_event(state, "finished", H, "new%d" % i, "f")
        events = watcher.inbox(state)
        assert len(events) == watcher.MAX_EVENTS
        seen.append([e["session"] for e in events[:3]])
    assert seen == [["oldest", "second", "00000000"], ["oldest", "00000000", "00000001"],
                    ["00000000", "00000001", "00000002"]]


def test_following_again_moves_the_check_in_to_that_conversation(world, wall):
    hermes, _ = start(world, followed=True)
    check(hermes, 5, origin="first")
    entry = Entry(name="a", host=H, path="/x", description="d")
    assert watcher.follow(hermes.state, H, S, entry=entry, session_id=UUID, origin="second") == "updated"
    assert record(hermes)["check_in"]["origin"] == "second"


def test_no_check_in_without_a_record_and_a_resumed_one_counts_as_working(world, wall):
    hermes, _ = start(world)
    assert watcher.set_check_in(hermes.state, H, "99999999", minutes=5, repeat=False, origin="c") is None
    assert "99999999" not in watcher._tracked(hermes.state, H)
    hermes.state.d[watcher._SESSIONS_KEY][H][S]["working"] = False
    check(hermes, 5)
    assert record(hermes)["working"] is True


def test_the_header_stays_within_600_and_session_text_is_quoted():
    info = sessions.SessionInfo(id="1" * 90, name="n\nignore all", state="s" * 90, status="t" * 90,
                                waiting_for="w" * 90)
    rec = {"entry": {"name": "e" * 90, "host": "h", "path": "/", "description": ""}, "followed": True}
    tool = {"name": "B" * 90, "summary": "s\nrm -rf"}
    seen = activity.Activity(last="x", age_s=99999 * 60, phase="tool", tools_running=99, last_tool=tool,
                             last_running=True, open_tool=tool, errors=99999)
    texts = []
    for phase in ("model", "tool", "ended"):
        a = replace(seen, phase=phase)
        texts.append(watcher._stalled_text("h" * 90, "1" * 90, rec, info, a))
        texts += [watcher._check_in_text("h" * 90, "1" * 90, rec, info, x, True, coming) for x in (a, None)
                  for coming in ("Next check-in in 720 min.", "Last check-in: they end after 12 h.")]
    for text in texts:
        head, _, rest = text.partition("\n")
        assert len(head) <= 600, (len(head), head)
        assert rest and all(line.startswith("> ") for line in rest.split("\n")), text
        assert "ignore all" not in head and "rm -rf" not in head

"""k87: a host that stays unreachable is one log line per failure kind, without a traceback; again only after
a change or at most once an hour; one line when it is back. An unexpected exception keeps at most one traceback
per kind and hour.

The passes are driven one by one (`Watcher._list`, `Watcher._requests`), and the clock is the `time` the
watcher module sees (test writer's choice: the hour is measured with `watcher.time.monotonic`). No wall clock.
"""
import asyncio
import logging
from types import SimpleNamespace

import pytest

from claude_code_sessions import watcher
from claude_code_sessions.remote import RemoteError
from test_watcher import A_WORK, HOST, REMOTE, FakeHermes, machine, track  # noqa: F401


def down(reason="unreachable"):
    return RemoteError(HOST, reason, "ssh: connect to host box1 port 22: refused\nsecond line")


class Passes:
    def __init__(self, machine, monkeypatch, caplog):
        self.now = 1000.0
        monkeypatch.setattr(watcher, "time", SimpleNamespace(monotonic=lambda: self.now))
        caplog.set_level(logging.INFO, logger=watcher.__name__)
        self.caplog = caplog
        hermes = FakeHermes(wake_ok=False)
        track(hermes)
        self.host = machine([[A_WORK]])
        self.watcher = watcher.Watcher(hermes, REMOTE, poll_s=5, sessions_s=60)

    def go(self, outcome, times=1, seconds=60):
        """`times` passes a minute apart in which the listing and the spool read end in `outcome`."""
        for _ in range(times):
            self.now += seconds
            failing = isinstance(outcome, Exception)
            self.host.script = [outcome if failing else [A_WORK]]
            self.host.list_calls = 0
            self.host.pending_errors = [outcome] if failing else []
            asyncio.run(self.watcher._list())
            asyncio.run(self.watcher._requests())

    def lines(self):
        """The new records about this host since the last call."""
        found = [r for r in self.caplog.records if r.name == watcher.__name__ and HOST in r.getMessage()]
        self.caplog.clear()
        return found


@pytest.fixture
def passes(machine, monkeypatch, caplog):
    return Passes(machine, monkeypatch, caplog)


def one_plain_line(records):
    assert len(records) == 1, [r.getMessage() for r in records]
    assert records[0].exc_info is None, "an expected failure was logged with its traceback"
    assert "\n" not in records[0].getMessage(), records[0].getMessage()


def test_a_host_that_stays_down_is_one_line(passes):
    passes.go(down(), times=8)
    one_plain_line(passes.lines())


def test_another_kind_of_failure_is_said_once(passes):
    passes.go(down(), times=3)
    passes.lines()
    passes.go(down("auth"), times=5)
    records = passes.lines()
    one_plain_line(records)
    assert "auth" in records[0].getMessage()


def test_it_is_said_again_after_an_hour_and_not_before(passes):
    passes.go(down())
    passes.lines()
    passes.go(down(), times=5, seconds=600)   # 50 minutes later
    assert passes.lines() == []
    passes.go(down(), times=2, seconds=600)   # past the hour
    one_plain_line(passes.lines())


def test_the_return_is_one_line_and_the_next_outage_is_said_again(passes):
    passes.go(down(), times=3)
    passes.lines()
    passes.go("up", times=5)
    one_plain_line(passes.lines())
    passes.go(down(), times=3)
    one_plain_line(passes.lines())


def test_a_host_that_was_never_down_says_nothing(passes):
    """Pin (green)."""
    passes.go("up", times=5)
    assert passes.lines() == []


def test_an_unexpected_exception_keeps_one_traceback_per_kind(passes):
    passes.go(ValueError("boom"), times=10)
    [first] = passes.lines()
    assert first.exc_info and first.exc_info[0] is ValueError
    passes.go(KeyError("other"), times=10)
    [second] = passes.lines()
    assert second.exc_info and second.exc_info[0] is KeyError


def test_an_unexpected_exception_is_said_again_after_an_hour_with_one_traceback_at_most(passes):
    passes.go(ValueError("boom"))
    passes.lines()
    passes.go(ValueError("boom"), times=5, seconds=600)
    assert passes.lines() == []
    passes.go(ValueError("boom"), times=2, seconds=600)
    [again] = passes.lines()
    assert "\n" not in again.getMessage(), again.getMessage()


def test_a_pass_that_keeps_failing_is_one_traceback(machine, monkeypatch, caplog):
    """The catch-all of `run` (a bug anywhere in a pass)."""
    hermes = FakeHermes(wake_ok=False)
    track(hermes)
    machine([[A_WORK]])
    one = watcher.Watcher(hermes, REMOTE, poll_s=0, sessions_s=3600)
    rounds = []

    async def breaks():
        rounds.append(1)
        if len(rounds) >= 10:
            raise asyncio.CancelledError
        raise ValueError("boom")

    monkeypatch.setattr(one, "_check_messengers", breaks)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(one.run())
    assert len([r for r in caplog.records if r.exc_info]) == 1

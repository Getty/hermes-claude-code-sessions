"""How often the hosts are asked while only the column beside the chat or the status bar item looks (card k159;
docs/architecture.md 6.9). No ssh, no Hermes, no waiting: the clock, the wall clock and the poll loop's sleep are
injected, the fakes are those of test_overview.

Decisions of the test writer (not of the maintainer): a "question" is one call of the fake `list_sessions` for box1;
times are whole seconds after the loop started.
"""
import pytest

from claude_code_sessions import overview

from test_overview import S_A, parts, world  # noqa: F401  (fixtures)


class Over(Exception):
    pass


def paced(parts, ov, seconds, at=None):
    """Runs the poll loop for `seconds` and returns when box1 was asked. `at`: {second: what happens then},
    seconds that are multiples of TICK_S."""
    asked, start = [], parts.clock.t
    answers = parts.world.answers["box1"]

    def listed(_remote):
        asked.append(round(parts.clock.t - start))
        return list(listed.sessions)

    listed.sessions = answers
    parts.world.answers["box1"] = listed
    todo = dict(at or {})

    def on_sleep(_n):
        now = round(parts.clock.t - start)
        if now in todo:
            todo.pop(now)(listed)
        if now >= seconds:
            raise Over

    parts.clock.on_sleep = on_sleep
    with pytest.raises(Over):
        ov.poll_loop()
    assert not todo, "a step of the test never ran: %s" % sorted(todo)
    return asked


def every(first, last, step):
    return list(range(first, last + 1, step))


def standing_by(parts):
    ov = parts.make()
    ov.viewer_open(standby=True)
    return ov


def test_the_intervals_are_the_ones_of_the_card():
    assert (overview.TICK_S, overview.STANDBY_S, overview.LIVELY_S) == (10, 60, 120)


def test_quiet_with_only_standby_viewers_the_hosts_are_asked_every_60_s(parts):
    ov = standing_by(parts)
    asked = paced(parts, ov, 600)
    # the first listing is a change: every 10 s for 120 s, then once a minute
    assert asked == every(0, 110, 10) + every(170, 590, 60), asked


def test_a_listing_that_shows_something_new_brings_10_s_back_for_120_s(parts):
    ov = standing_by(parts)

    def new_session(listed):
        listed.sessions = [S_A]

    asked = paced(parts, ov, 700, {300: new_session})
    assert [t for t in asked if t >= 300] == every(350, 460, 10) + every(520, 640, 60), asked


def test_invalidate_counts_as_a_change(parts):
    ov = standing_by(parts)
    asked = paced(parts, ov, 600, {300: lambda _l: ov.invalidate()})
    assert [t for t in asked if t >= 300] == every(300, 410, 10) + every(470, 590, 60), asked


def test_expect_change_brings_10_s_back_without_forgetting_answers(parts):
    ov = standing_by(parts)
    asked = paced(parts, ov, 600, {300: lambda _l: ov.expect_change()})
    assert [t for t in asked if t >= 300] == every(300, 410, 10) + every(470, 590, 60), asked


def test_a_page_viewer_holds_10_s_and_leaving_falls_back(parts):
    ov = standing_by(parts)
    asked = paced(parts, ov, 600, {300: lambda _l: ov.viewer_open(), 400: lambda _l: ov.viewer_close()})
    assert [t for t in asked if 300 <= t < 400] == every(300, 390, 10), asked
    assert [t for t in asked if t >= 400] == every(450, 570, 60), asked


def test_a_get_of_the_page_holds_10_s_for_its_lease_then_falls_back(parts):
    ov = standing_by(parts)
    asked = paced(parts, ov, 600, {300: lambda _l: ov.touch()})
    assert [t for t in asked if 300 <= t < 360] == every(300, 350, 10), asked
    assert [t for t in asked if t >= 360] == every(410, 590, 60), asked


def test_the_last_standby_viewer_leaving_ends_the_poll(parts):
    ov = parts.make()
    ov.viewer_open(standby=True)
    ov.viewer_open(standby=True)
    ov.viewer_close(standby=True)
    assert ov.wanted()
    ov.viewer_close(standby=True)
    assert not ov.wanted()
    ov.poll_loop()
    assert parts.world.asked == {} and parts.clock.slept == []


def test_a_page_viewer_leaving_does_not_take_a_standby_viewer_along_nor_the_other_way(parts):
    ov = parts.make()
    ov.viewer_open()
    ov.viewer_open(standby=True)
    ov.viewer_close()
    ov.viewer_close()          # one too many of the page
    assert ov.wanted()
    ov.viewer_close(standby=True)
    assert not ov.wanted()


def test_gets_of_a_standby_viewer_keep_the_poll_and_ask_once_a_minute(parts):
    """A socket that is a no-op (OAuth remote): a GET every 15 s is all there is."""
    ov = parts.make()
    ov.touch(standby=True)
    assert len(parts.spawned) == 1

    steps = {t: (lambda _l: ov.touch(standby=True)) for t in every(30, 600, 30)}
    asked = paced(parts, ov, 600, steps)
    assert [t for t in asked if t >= 120] == every(170, 590, 60), asked


def test_without_another_get_the_lease_of_a_standby_one_ends_after_60_s(parts):
    ov = parts.make()
    ov.touch(standby=True)
    ov.poll_loop()
    assert parts.clock.slept == [10] * 6
    assert not ov.wanted()


def test_recent_is_the_last_snapshot_while_the_standby_poll_has_not_missed_a_turn(parts):
    ov = parts.make()
    assert ov.recent() is None
    payload = ov.snapshot()
    parts.clock.t += 69
    assert ov.recent() == payload
    parts.clock.t += 1
    assert ov.recent() is None

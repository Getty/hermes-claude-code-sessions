"""k95: a tool input too deeply nested is bounded or replaced by a marker before it is shown or stored;
the request ends as a doubt, never an allow; the watcher goes on.

The state is Hermes' real PluginState (it writes with indent=2 and has the 10 MB quota), in a throwaway
HERMES_HOME. Marker (test writer's choice): the stored input stays a dict and, when it is not the input
itself, has the key "truncated", as `judge._bounded_input` already writes for long inputs.
"""
import asyncio
import json

import pytest

from claude_code_sessions import judge
from test_watcher import (A_WORK, POLL, REMOTE, SESSIONS, FakeHermes, events, machine,  # noqa: F401
                          request, track)


@pytest.fixture
def hermes(tmp_path, monkeypatch):
    from hermes_cli.plugins_state import PluginState
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    made = FakeHermes(answer="allow: fits", wake_ok=False)
    made.state = PluginState("claude-code-sessions")
    return made


def nested(depth):
    value = "x"
    for _ in range(depth):
        value = [value]
    return value


def run_watcher(hermes):
    """As test_watcher's, with room for the slow stack overflows of a failing run."""
    from claude_code_sessions.watcher import Watcher
    asyncio.run(asyncio.wait_for(Watcher(hermes, REMOTE, poll_s=POLL, sessions_s=SESSIONS).run(), 60))


def size(hermes):
    return hermes.state.path.stat().st_size


def test_a_too_deep_input_is_one_doubt_and_the_next_request_is_judged(machine, hermes):
    track(hermes)
    host = machine([[A_WORK]] * 8 + [[]],
                   requests=[request("req-1", tool_input={"command": nested(200_000)}), request("req-2")])
    run_watcher(hermes)

    assert host.answers == [("req-2", "allow")]
    assert len(hermes.doubts) == 1, "the doubt was sent %d times" % len(hermes.doubts)
    [event] = events(hermes, "doubt")
    assert event["request_id"] == "req-1" and "truncated" in event["tool_input"]
    assert len(json.dumps(event["tool_input"])) <= judge.MAX_INPUT_CHARS + 200


def test_a_nesting_that_fits_in_few_characters_does_not_fill_the_state(machine, hermes):
    """2000 levels are about 4000 characters, under MAX_INPUT_CHARS, but Hermes' indented state.json
    takes megabytes for them."""
    hermes.answer = "doubt: unclear"
    track(hermes)
    machine([[A_WORK]] * 4 + [[]], requests=[request(tool_input={"command": nested(2000)})])
    run_watcher(hermes)

    assert len(events(hermes, "doubt")) == 1
    assert size(hermes) < 100_000, "state.json is %d bytes for one request" % size(hermes)


@pytest.mark.parametrize("depth", [2000, 200_000])
def test_the_decision_log_takes_a_deep_input_bounded(hermes, depth):
    req = request(tool_input={"command": nested(depth)}, tool_name="AskUserQuestion")
    judge.log_decision(hermes.state, req, judge.Verdict("deny", "r"), by="hermes")

    [entry] = judge.decisions(hermes.state)
    assert "truncated" in entry["tool_input"]
    assert size(hermes) < 100_000, "state.json is %d bytes for one decision" % size(hermes)

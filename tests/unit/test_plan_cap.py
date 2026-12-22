"""k94: a plan in an inbox event is at most 16 KB of UTF-8 text. A longer one is stored as
`{"plan": <cut text ending in a marker line>, "plan_cut": true}`; reason and `claude_inbox list` say that
it is cut, that allowing approves the whole plan, and name `claude attach`. A plan that fits stays whole,
without `plan_cut`. `planFilePath`, a short field of Claude Code's own, may stay beside a cut plan.
200 open plan doubts stay under 5 MB of state. Allow sends the whole input from the spool.

Test writer's choices: the marker line may come on top of the 16 KB (at most 600 bytes), and it says
"cut"; the cut keeps nearly all of the 16 KB.
"""
import asyncio
import concurrent.futures
import json
import re
from pathlib import Path

import pytest

from claude_code_sessions import judge, permissions, tools, watcher
from claude_code_sessions.permissions import PermissionRequest
from claude_code_sessions.remote import Remote
from test_watcher import A_WORK, HOST, FakeHermes, Store, events, request, track

PLAN_CAP = 16384
MARKER_ROOM = 600
APPROVES_WHOLE = re.compile(r"(?i)allow[^.;]*approv[^.;]*whole plan")


@pytest.fixture
def hermes(tmp_path, monkeypatch):
    from hermes_cli.plugins_state import PluginState
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    made = FakeHermes(wake_ok=False)
    made.state = PluginState("claude-code-sessions")

    def spawn(coro):   # claude_inbox list resumes the watchers: none runs here
        coro.close()
        return concurrent.futures.Future()

    made.spawn = spawn
    track(made)
    return made


def deps(hermes):
    return tools.Deps(hermes=hermes, registry_path=Path("unused"), remote=lambda alias: Remote(host=alias))


def doubt(hermes, tool_input, id="req-1"):
    one = watcher.Watcher(hermes, Remote(host=HOST), poll_s=1, sessions_s=1)
    req = request(id, tool_input=tool_input, tool_name="ExitPlanMode")
    verdict = judge.Verdict("doubt", watcher._EXIT_PLAN_MODE_DOUBT)
    asyncio.run(one._doubt(req, verdict, A_WORK.id, watcher._tracked(hermes.state, HOST)[A_WORK.id]))
    return events(hermes, "doubt")[-1]


def plan_of(line, chars):
    return "# Plan\n" + line * (chars // len(line))


def exactly(bytes_):
    return "# Plan\n" + "x" * (bytes_ - len("# Plan\n"))


def assert_cut(tool_input, plan):
    assert {"plan", "plan_cut"} <= set(tool_input) <= {"plan", "plan_cut", "planFilePath"}, sorted(tool_input)
    assert tool_input.get("planFilePath", "/p.md") == "/p.md"
    assert tool_input["plan_cut"] is True
    shown = tool_input["plan"]
    size = len(shown.encode("utf-8"))
    assert PLAN_CAP - 1000 <= size <= PLAN_CAP + MARKER_ROOM, size
    kept, marker = shown.rstrip("\n").rsplit("\n", 1)
    assert "cut" in marker.lower(), marker
    assert plan.startswith(kept), "the text before the marker line is not the start of the plan"


@pytest.mark.parametrize("line", ["- step with detail\n", "- Schritt \u00fcber \U0001F600\n"], ids=["ascii", "wide"])
def test_a_long_plan_is_cut_at_16_kb_with_a_marker_line(hermes, line):
    plan = plan_of(line, 200_000)
    assert_cut(doubt(hermes, {"plan": plan, "planFilePath": "/p.md"})["tool_input"], plan)


def test_a_plan_one_byte_too_long_is_cut(hermes):
    plan = exactly(PLAN_CAP + 1)
    assert doubt(hermes, {"plan": plan})["tool_input"].get("plan_cut") is True


@pytest.mark.parametrize("plan", [plan_of("- step\n", 5000), exactly(PLAN_CAP)], ids=["short", "exactly_16_kb"])
def test_a_plan_that_fits_stays_whole_without_plan_cut(hermes, plan):
    """Pin (green)."""
    given = {"plan": plan, "planFilePath": "/p.md"}
    event = doubt(hermes, given)
    assert event["tool_input"] == given
    assert "cut" not in event["reason"].lower(), event["reason"]


def test_other_fields_of_a_plan_request_are_bounded_too(hermes):
    event = doubt(hermes, {"plan": "# short", "extra": "y" * 500_000})
    assert event["tool_input"]["plan"] == "# short" and "plan_cut" not in event["tool_input"]
    assert len(json.dumps(event["tool_input"])) <= PLAN_CAP + MARKER_ROOM


def test_the_reason_says_cut_whole_approval_and_claude_attach(hermes):
    event = doubt(hermes, {"plan": plan_of("- step\n", 200_000)})
    reason = event["reason"]
    assert "cut" in reason.lower() and "claude attach" in reason, reason
    assert APPROVES_WHOLE.search(reason), reason
    [(_key, line, _choices)] = hermes.doubts
    for text in (reason, event["text"], line):
        assert "the whole plan is in" not in text, text


def test_claude_inbox_list_says_it_too(hermes):
    doubt(hermes, {"plan": plan_of("- step\n", 200_000)})
    out = json.loads(tools.claude_inbox({"action": "list"}, deps(hermes)))
    assert out["status"] == "ok", out
    [event] = out["events"]
    said = " ".join(str(v) for k, v in event.items() if k != "tool_input")
    assert "cut" in said.lower() and "claude attach" in said and APPROVES_WHOLE.search(said), said


def test_the_page_gets_the_cut_plan_without_asking_the_host(hermes):
    plan = plan_of("- step\n", 200_000)
    doubt(hermes, {"plan": plan})

    def no_ssh(_alias):
        raise AssertionError("the page's permission list asked the host")

    out = tools.page_permissions(tools.Deps(hermes=hermes, registry_path=Path("unused"), remote=no_ssh))
    [shown] = out["permissions"]
    assert_cut(shown["tool_input"], plan)
    assert "claude attach" in shown["reason"]


def test_allow_of_a_cut_plan_answers_with_the_whole_input_from_the_spool(hermes, monkeypatch):
    """Pin (green)."""
    whole = {"plan": plan_of("- step\n", 200_000), "planFilePath": "/p.md"}
    doubt(hermes, whole)
    answered = []
    monkeypatch.setattr(permissions, "pending", lambda remote: [
        PermissionRequest(id="req-1", session_id=A_WORK.session_id, cwd=A_WORK.cwd, tool_name="ExitPlanMode",
                          tool_input=whole, suggestions=[])])
    monkeypatch.setattr(permissions, "answer",
                        lambda remote, id, behavior, message="", updated_input=None:
                        answered.append((id, behavior, updated_input)))
    out = json.loads(tools.claude_inbox({"action": "answer", "id": "req-1", "decision": "allow",
                                         "basis": "interpreted", "user_words": "go on"}, deps(hermes)))
    assert out["status"] == "ok", out
    assert answered == [("req-1", "allow", whole)]


def test_200_open_plan_doubts_stay_under_5_mb(hermes):
    """In memory, measured as Hermes' PluginState writes it (indent=2, ensure_ascii=False, UTF-8)."""
    memory = Store()
    memory.d = {"watch_sessions": hermes.state.get("watch_sessions")}
    hermes.state = memory
    plan = {"plan": plan_of("- step with detail\n", 60_000)}
    for n in range(watcher.MAX_EVENTS):
        doubt(hermes, plan, id="req-%d" % n)
    assert len(events(hermes, "doubt")) == watcher.MAX_EVENTS
    size = len(json.dumps(memory.d, ensure_ascii=False, indent=2).encode("utf-8"))
    assert size < 5 * 1024 * 1024, size

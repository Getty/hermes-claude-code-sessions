"""Reading a session's result from its Claude Code transcript (docs/architecture.md 6.7) and
choosing the target session (6.3 point 3).

ssh is replaced by tests/fake_ssh, which runs the command locally with HOME in tmp_path; the
transcript is a hand-written file under `<home>/.claude/projects/<dir>/<sessionId>.jsonl`.
No Claude Code session is started. The module is imported inside each test: a missing
claude_code_sessions.transcript must fail the tests, not skip them.

Observed on a real transcript (structure only): Claude Code writes one JSONL line per content
block, so an assistant turn is several lines (`thinking`, `text`, `tool_use` each alone); tool
results are `type: "user"` lines with `tool_result` content; many other line types (`system`,
`attachment`, `api-request-blob` with `text` content, ...) sit in between.
Observed on ~/.claude/projects: every character of the cwd outside [A-Za-z0-9-] becomes "-"
(a "/.claude/" in a cwd shows as "--claude-"); underscores and spaces were not present
among the local names, so that part rests on the rule given with the task.

Decisions of the test writer (not of the maintainer):
- `last_replies` returns the texts oldest first; one string per assistant message that has a
  text block; a line that is not JSON is skipped.
- `read_result` must reach replies that are followed by 40 lines of other transcript noise.
- `pick_target(entry, sessions, wanted)` gets the sessions of that entry already (as from
  `sessions_for`); it does not filter by cwd itself. `wanted` matches `id`, `name` or
  `session_id` exactly.
"""
import json
import os
from pathlib import Path

import pytest

FAKE_SSH = str(Path(__file__).resolve().parent.parent / "fake_ssh")
HOST = "box1"
SID = "0f8fad5b-d9cb-469f-a165-70867728950e"
CWD = "/srv/work/my.proj"
DIR = "-srv-work-my-proj"


def tr():
    from claude_code_sessions import transcript

    return transcript


def make_remote():
    from claude_code_sessions.remote import Remote

    return Remote(host=HOST, ssh=(FAKE_SSH,))


def info(**kw):
    from claude_code_sessions.sessions import SessionInfo

    base = dict(id="aaaa1111", session_id=SID, cwd=CWD, kind="background", name=None,
                state=None, status=None, waiting_for=None, pid=None)
    base.update(kw)
    return SessionInfo(**base)


def entry(path=CWD):
    from claude_code_sessions.registry import Entry

    return Entry(name="proj", host=HOST, path=path, description="d")


def assistant(*blocks):
    return json.dumps({"type": "assistant",
                       "message": {"role": "assistant", "content": list(blocks)}})


def text(t):
    return {"type": "text", "text": t}


TOOL_USE = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}


def tool_result(t="listing"):
    return json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": t}]}})


# project_dir_name

@pytest.mark.parametrize("cwd, expected", [
    ("/home/user/dev/my.proj", "-home-user-dev-my-proj"),
    ("/home/user/sessions/.dev/spike", "-home-user-sessions--dev-spike"),
    ("/srv/my_app v2", "-srv-my-app-v2"),
    ("/srv/Ab-9/ünï", "-srv-Ab-9--n-"),
])
def test_project_dir_name_matches_claude(cwd, expected):
    assert tr().project_dir_name(cwd) == expected


# last_replies

def test_last_replies_skips_tool_results():
    jsonl = "\n".join([
        assistant(text("first")),
        assistant(TOOL_USE),
        tool_result("a tool result that is not a reply"),
        assistant(text("second")),
    ])

    assert tr().last_replies(jsonl, 5) == ["first", "second"]


def test_last_replies_takes_only_the_last_n_oldest_first():
    jsonl = "\n".join(assistant(text(w)) for w in ["one", "two", "three", "four"])

    assert tr().last_replies(jsonl, 2) == ["three", "four"]
    assert tr().last_replies(jsonl) == ["two", "three", "four"]  # default n = 3


def test_last_replies_counts_text_of_a_mixed_message_but_not_a_message_without_text():
    jsonl = "\n".join([
        assistant(text("before the tool"), TOOL_USE),
        assistant({"type": "thinking", "thinking": "hmm", "signature": "x"}),
        assistant(TOOL_USE),
    ])

    assert tr().last_replies(jsonl, 3) == ["before the tool"]


def test_last_replies_ignores_user_text_and_other_line_types():
    jsonl = "\n".join([
        json.dumps({"type": "user", "message": {"role": "user", "content": [text("a question")]}}),
        json.dumps({"type": "api-request-blob", "message": {"content": [text("blob")]}}),
        json.dumps({"type": "system", "content": "note"}),
        assistant(text("the answer")),
    ])

    assert tr().last_replies(jsonl, 3) == ["the answer"]


def test_last_replies_picks_up_the_synthetic_model_not_found_error():
    """k72: Claude Code 2.1.345 writes an unknown model as an assistant line (model "<synthetic>",
    isApiErrorMessage, error model_not_found) with a text block; that text is the reply the watcher quotes
    when the session ends `failed`. Fixture shaped like the live line."""
    jsonl = (Path(__file__).resolve().parent / "fixtures" / "transcript-model-not-found.jsonl").read_text(
        encoding="utf-8")
    [reply] = tr().last_replies(jsonl, 3)
    assert reply.startswith("There's an issue with the selected model ("), reply


def test_last_replies_skips_lines_that_are_not_json():
    jsonl = "\n".join(["not json {", assistant(text("kept")), ""])

    assert tr().last_replies(jsonl, 3) == ["kept"]


def test_last_replies_of_nothing_is_empty():
    assert tr().last_replies("", 3) == []


# read_result

@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    return h


def write_transcript(home, lines, cwd_dir=DIR, sid=SID):
    d = home / ".claude" / "projects" / cwd_dir
    d.mkdir(parents=True)
    (d / (sid + ".jsonl")).write_text("\n".join(lines) + "\n")


def test_read_result_returns_last_replies_from_the_transcript(home):
    noise = [json.dumps({"type": "system", "content": "n%d" % i}) for i in range(40)]
    write_transcript(home, [
        assistant(text("old")), tool_result(), assistant(text("middle")),
        assistant(text("final")), *noise,
    ])

    assert tr().read_result(make_remote(), info(), 2) == ["middle", "final"]


def test_read_result_uses_the_sessions_own_file(home):
    other = "11111111-2222-4333-8444-555555555555"
    write_transcript(home, [assistant(text("mine"))])
    (home / ".claude" / "projects" / DIR / (other + ".jsonl")).write_text(
        assistant(text("someone else")) + "\n")

    assert tr().read_result(make_remote(), info()) == ["mine"]


@pytest.mark.parametrize("bad", ["../../etc/passwd", "abc", SID + "; true", "", None])
def test_read_result_rejects_a_non_uuid_session_id_before_ssh(home, tmp_path, monkeypatch, bad):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))

    with pytest.raises(ValueError):
        tr().read_result(make_remote(), info(session_id=bad))

    assert not log.exists()


# pick_target

def test_pick_target_one_session_is_returned_itself():
    only = info(id="aaaa1111")

    assert tr().pick_target(entry(), [only], None) is only


def test_pick_target_no_session_is_none():
    assert tr().pick_target(entry(), [], None) is None
    assert tr().pick_target(entry(), [], "aaaa1111") is None


def test_pick_target_many_without_choice_returns_list():
    a, b = info(id="aaaa1111"), info(id="bbbb2222", session_id="22222222-2222-4222-8222-222222222222")

    got = tr().pick_target(entry(), [a, b], None)

    assert isinstance(got, list)
    assert got == [a, b]


@pytest.mark.parametrize("wanted, expect", [
    ("bbbb2222", "b"),
    ("the second", "b"),
    ("22222222-2222-4222-8222-222222222222", "b"),
    ("aaaa1111", "a"),
])
def test_pick_target_wanted_matches_id_name_or_session_id(wanted, expect):
    a = info(id="aaaa1111", name="the first")
    b = info(id="bbbb2222", name="the second", session_id="22222222-2222-4222-8222-222222222222")

    assert tr().pick_target(entry(), [a, b], wanted) is {"a": a, "b": b}[expect]


def test_pick_target_wanted_matching_nothing_is_none():
    a, b = info(id="aaaa1111", name="x"), info(id="bbbb2222", name="y")

    assert tr().pick_target(entry(), [a, b], "cccc3333") is None
    assert tr().pick_target(entry(), [a], "cccc3333") is None

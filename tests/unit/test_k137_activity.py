"""Card k137: activity.py, its real bash script on transcripts in a throwaway home, with every awk at hand.

The script's answer is read by `activity.parse`, as the watcher and `claude_sessions status` read it."""
import json
import os
import shutil
import subprocess

import pytest

from claude_code_sessions import activity
from claude_code_sessions.sessions import SessionInfo

from fakes import posix_only
from k137_lines import call, dump, result, said, stamp, user

pytestmark = posix_only("runs the script with a posix bash and awk")

U = "11111111-2222-4333-8444-%012d"
ONE = "00000001"

AWKS = {name: cmd for name, cmd in (("awk", "awk"), ("mawk", "mawk"), ("gawk", "gawk"), ("busybox", "busybox awk"))
        if shutil.which(cmd.split()[0])}


@pytest.fixture(params=list(AWKS))
def home(tmp_path, request):
    (tmp_path / "bin").mkdir()
    (tmp_path / "h").mkdir()
    words = AWKS[request.param].split()
    exe = tmp_path / "bin/awk"
    exe.write_text('#!/bin/sh\nexec %s "$@"\n' % " ".join([shutil.which(words[0]), *words[1:]]))
    exe.chmod(0o755)
    return tmp_path / "h"


def info(n=1, cwd="/x"):
    return SessionInfo(id="%08d" % n, session_id=U % n, cwd=cwd, state="working", status="busy")


def write(home, n, *lines, folder="-x", order="new", end="\n"):
    path = home / ".claude/projects" / folder / ((U % n) + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(line if isinstance(line, str) else dump(line, order) for line in lines) + end,
                    encoding="utf-8")
    return path


def ask(home, *infos, errors=(), **env):
    infos = infos or (info(),)
    done = subprocess.run(activity.argv(infos, errors), cwd="/", capture_output=True, timeout=30,
                          env={"HOME": str(home), "PATH": "%s/bin:/usr/bin:/bin" % home.parent, **env})
    assert done.returncode == 0 and done.stderr == b"", done
    return activity.parse(done.stdout.decode("utf-8", "replace"), infos)


both = pytest.mark.parametrize("order", ["new", "sorted"])


@both
def test_an_open_call_is_the_tool_phase(home, order):
    write(home, 1, user("go", 900), call("t1", "Bash", {"command": "make test"}, 700), order=order)
    a = ask(home)[ONE]
    assert (a.phase, a.tools_running, a.last_running, a.errors) == ("tool", 1, True, None)
    assert a.open_tool == a.last_tool == {"name": "Bash", "summary": "make test"}
    assert 699 <= a.age_s <= 760


@both
def test_after_a_result_claude_owes_the_step_and_the_errors_are_counted(home, order):
    write(home, 1, call("t1", "Read", {"file_path": "/a b"}, 100), result("t1", 90, error=True),
          said("x", 80, isApiErrorMessage=True), result("tz", 70, error=False), order=order)
    a = ask(home, errors={ONE})[ONE]
    assert (a.phase, a.tools_running, a.open_tool, a.errors) == ("model", 0, None, 2)
    assert a.last_tool == {"name": "Read", "summary": "/a b"} and not a.last_running


@both
def test_claudes_last_word_ends_the_turn(home, order):
    write(home, 1, user("go", 60), said("done", 50), order=order)
    assert ask(home)[ONE].phase == "ended"


@both
@pytest.mark.parametrize("text", ["<command-name>/clear</command-name>",
                                  "<local-command-stdout>x</local-command-stdout>",
                                  [{"type": "text", "text": "[Request interrupted by user for tool use]"}]],
                         ids=["command", "stdout", "interrupt"])
def test_a_local_command_or_an_interrupt_ends_the_turn_and_its_calls(home, order, text):
    write(home, 1, call("t1", "Bash", {}, 60), user(text, 50), order=order)
    a = ask(home)[ONE]
    assert (a.phase, a.tools_running) == ("ended", 0)


@both
@pytest.mark.parametrize("body, running", [
    (result("t1", 50, text="<command-name>/x</command-name> [Request interrupted by user]"), 1),
    (result("t1", 50, text=[{"type": "text", "text": "<command-name>/x"}]), 1),
    (user("why <command-name>?", 50), 2)], ids=["result-text", "result-blocks", "prompt-mentions"])
def test_the_marks_inside_a_result_or_a_prompt_end_nothing(home, order, body, running):
    write(home, 1, call("t0", "Bash", {}, 60), call("t1", "Bash", {}, 60), body, order=order)
    a = ask(home)[ONE]
    assert (a.phase, a.tools_running) == ("tool", running)


@both
def test_only_the_lines_own_type_and_time_count(home, order):
    write(home, 1, call("t1", "X", {"type": "user", "timestamp": "2001-01-01T00:00:00.000Z", "q": 'a\\"{{'}, 60),
          order=order)
    a = ask(home)[ONE]
    assert a.phase == "tool" and a.age_s < 120
    write(home, 1, result("t1", 50, toolUseResult={"timestamp": "2001-01-01T00:00:00.000Z", "type": "assistant"}),
          order=order)
    a = ask(home)[ONE]
    assert a.phase == "model" and a.age_s < 120


def test_several_sessions_each_get_their_own_answer(home):
    write(home, 1, said("a", 10))
    write(home, 3, result("q", 2000))
    got = ask(home, info(1), info(2), info(3))
    assert set(got) == {ONE, "00000003"}                       # 2 has no transcript (yet)
    assert (got[ONE].phase, got["00000003"].phase) == ("ended", "model")
    assert got[ONE].age_s < 120 and got["00000003"].age_s >= 2000


def test_a_transcript_under_the_worktrees_folder_is_found(home):
    write(home, 1, result("q", 20), folder="-x--claude-worktrees-w")
    assert ask(home)[ONE].phase == "model"


@both
def test_a_half_written_last_line_and_other_lines_are_passed_over(home, order):
    # only the closing brace is missing: type and time are already there
    write(home, 1, said("a", 300), '{"type":"system","timestamp":"%s"}' % stamp(5), dump(result("q", 1), order)[:-1],
          order=order, end="")
    a = ask(home)[ONE]
    assert a.phase == "ended" and a.age_s >= 299


def test_a_line_longer_than_the_window_is_read_from_further_back(home):
    write(home, 1, call("t1", "Read", {"file_path": "/p"}, 400), result("t1", 300, text="x" * 3_000_000))
    a = ask(home)[ONE]
    assert (a.phase, a.last_tool["name"]) == ("model", "Read") and 299 <= a.age_s < 400


def test_a_big_input_is_shortened_not_lost(home):
    write(home, 1, call("t1", "Write", {"content": 'é\\"\n\U0001F600' * 90000, "file_path": "/p/" + "ü\\" * 900}, 40),
          order="sorted")
    tool = ask(home)[ONE].last_tool
    assert tool["name"] == "Write" and tool["summary"].startswith("/p/ü\\ü"), tool
    json.dumps(tool, ensure_ascii=False).encode()   # no half character


def test_the_newest_subagents_line_is_a_sign_of_life(home):
    path = write(home, 1, call("t1", "Agent", {"description": "d"}, 4000))
    # (file, age of its line, mtime): the newest agent file counts; a journal is none
    for rel, age, mtime in (("subagents/agent-a.jsonl", 900, 1), ("subagents/workflows/wf_1/agent-b.jsonl", 100, 2),
                            ("subagents/workflows/wf_1/journal.jsonl", 1, 3)):
        sub = path.with_suffix("") / rel
        sub.parent.mkdir(parents=True, exist_ok=True)
        sub.write_text(dump(result("s", age)) + "\n")
        os.utime(sub, (mtime * 1000, mtime * 1000))
    a = ask(home)[ONE]
    assert 99 <= a.age_s <= 160 and (a.phase, a.tools_running) == ("tool", 1)


def test_a_session_whose_turn_comes_too_late_stays_empty(home):
    write(home, 1, said("a", 10))
    assert ask(home, SECONDS="100") == {}   # bash counts on from it: as after 100 s of a slow disk


def test_quiet_begins_at_the_limit_of_the_phase():
    assert activity.LIMIT_S == {"model": 600, "tool": 1800, "ended": 1800}
    for phase, limit in activity.LIMIT_S.items():
        for age, quiet in ((limit - 1, False), (limit, True)):
            assert activity.Activity("x", age, phase, 0, None, False, None).quiet is quiet


def test_a_session_without_a_uuid_is_not_asked_for():
    assert activity.argv([SessionInfo(id="x")]) is None


def test_output_that_is_not_the_scripts_is_no_answer():
    with pytest.raises(ValueError):
        activity.parse("bash: broken", [info()])

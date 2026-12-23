"""Searching a session's conversation: `transcript.search` and `claude_sessions` `result` with filters (k136).

ssh is tests/fake_ssh (tests/fake_ssh_windows for the Windows protocol), the transcripts are hand-written
files with invented content under a HOME in tmp_path. No Claude Code session is started. The search itself
starts a Python child for the pattern; the slow-pattern test checks that it is gone.

Not exercised on Windows.
"""
import json
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import winboot
from fakes import FAKE_SSH_WINDOWS_WORDS
from test_transcript_entries import DIR, SID, home, info, make_remote, text, tr, transcript_file  # noqa: F401

SKILL_MD = Path(__file__).resolve().parents[2] / "claude_code_sessions/skills/claude-code-sessions/SKILL.md"


def at(minute):
    return datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=minute)


def line(type_, content, minute=0, **extra):
    return json.dumps({"type": type_, "timestamp": at(minute).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                       "message": {"role": type_, "content": content}, **extra}, ensure_ascii=False)


def said(t, minute=0, **extra):
    return line("assistant", [text(t)], minute, **extra)


def asked(t, minute=0, **extra):
    return line("user", t, minute, **extra)


def call(tid, command, minute=0, **inp):
    inp = inp or {"command": command, "description": "do " + tid}
    return line("assistant", [{"type": "tool_use", "id": tid, "name": "Bash", "input": inp}], minute)


def result(tid, out, minute=0, error=False):
    return line("user", [{"type": "tool_result", "tool_use_id": tid, "content": out, "is_error": error}], minute)


def put(home, lines, tail=""):
    transcript_file(home).write_text("".join(x + "\n" for x in lines) + tail, encoding="utf-8", newline="\n")


def find(**kw):
    return tr().search(make_remote(), info(), **kw)


def shown(answer):
    return [m for passage in answer["passages"] for m in passage]


def hits(answer):
    return [m for m in shown(answer) if m.get("hit")]


def all_pages(**kw):
    """The hit texts of every page, newest page first as asked, returned oldest first."""
    pages, answer = [], find(**kw)
    while True:
        pages.append([m["text"] for m in hits(answer)])
        if "next_offset" not in answer:
            return [t for page in reversed(pages) for t in page]
        assert len(pages) < 200, "next_offset never ends"
        answer = find(offset=answer["next_offset"], **kw)


def numbered_talk(count, wanted):
    return [said("needle %d" % i if i in wanted else "m%d" % i, i % 50) for i in range(count)]


# --- hits and context ---------------------------------------------------------------------------


def test_a_hit_comes_with_two_messages_before_and_after(home):
    put(home, numbered_talk(20, {9}))
    answer = find(grep="needle")
    [passage] = answer["passages"]
    assert [m["text"] for m in passage] == ["m7", "m8", "needle 9", "m10", "m11"]
    assert [bool(m.get("hit")) for m in passage] == [False, False, True, False, False]
    assert [m["line"] for m in passage] == [8, 9, 10, 11, 12]
    assert passage[2]["kind"] == "assistant" and passage[2]["time"] == "2026-12-20T10:09:00.000Z"
    assert answer["matched"] == 1 and "next_offset" not in answer and "note" not in answer
    assert answer["searched"] == {"messages": 20, "from": at(0).isoformat(), "complete": True}


@pytest.mark.parametrize("wanted,passages", [
    ({3, 5}, [["m1", "m2", "needle 3", "m4", "needle 5", "m6", "m7"]]),                    # overlapping
    ({3, 8}, [["m1", "m2", "needle 3", "m4", "m5", "m6", "m7", "needle 8", "m9", "m10"]]),  # touching
    ({3, 9}, [["m1", "m2", "needle 3", "m4", "m5"], ["m7", "m8", "needle 9", "m10", "m11"]]),  # apart
    ({0, 14}, [["needle 0", "m1", "m2"], ["m12", "m13", "needle 14"]]),                    # both ends
])
def test_contexts_that_meet_are_one_passage_and_no_message_is_shown_twice(home, wanted, passages):
    put(home, numbered_talk(15, wanted))
    answer = find(grep="needle")
    assert [[m["text"] for m in p] for p in answer["passages"]] == passages
    assert len({m["line"] for m in shown(answer)}) == len(shown(answer))


def test_grep_ignores_case_and_anchors_at_line_ends(home):
    put(home, [said("first\nSECOND line\nthird")])
    assert find(grep="^second line$")["matched"] == 1
    assert find(grep="^line$")["matched"] == 0


def test_a_call_and_its_result_are_one_message(home):
    put(home, [asked("go"), call("t1", "git push origin"), said("between"), result("t1", "Everything up-to-date", 3)])
    [hit] = hits(find(grep="up-to-date"))
    assert hit["kind"] == "tool_call" and hit["line"] == 2 and hit["tool"] == "Bash: do t1"
    assert "git push origin" in hit["text"] and "error" not in hit
    assert find(grep=r"push[\s\S]*up-to-date")["matched"] == 1


def test_a_hit_beyond_the_pages_own_cap_is_found(home):
    put(home, [call("t1", "pytest"), result("t1", "x" * 9000 + " FAILED test_a", error=True), said("y" * 30000 + "tail")])
    [hit] = hits(find(grep="FAILED"))
    assert "FAILED test_a" in hit["text"] and hit["error"] is True
    assert find(grep="ytail")["matched"] == 1


# --- kinds --------------------------------------------------------------------------------------

PEER = '<cross-session-message from="uds:x" from-name="otter">peer words</cross-session-message>'


def every_kind():
    return [asked("user words"),                                                                  # 1
            asked("<command-name>/review</command-name><command-args>all</command-args>"),         # 2
            asked("<bash-input>ls</bash-input>"),                                                 # 3
            asked(PEER, isMeta=True),                                                             # 4
            said("assistant words"),                                                              # 5
            call("t1", "true"), result("t1", "fine"),                                             # 6, 7
            call("t2", "false"), result("t2", "boom", error=True),                                # 8, 9
            said("API Error: limit reached", isApiErrorMessage=True),                             # 10
            asked("[Request interrupted by user]")]                                               # 11


@pytest.mark.parametrize("kind,lines", [
    ("tool_call", [6, 8]), ("error", [8, 10]), ("assistant", [5, 10]), ("user", [1, 2, 3, 4])])
def test_each_kind_gives_only_its_messages_and_no_context(home, kind, lines):
    put(home, every_kind())
    answer = find(kind=kind)
    assert [m["line"] for m in shown(answer)] == lines and all(m["hit"] for m in shown(answer))
    assert answer["matched"] == len(lines)


def test_peer_sender_and_grep_within_a_kind(home):
    put(home, every_kind())
    [hit] = hits(find(kind="user", grep="peer words"))
    assert hit["from"] == "otter"
    assert find(kind="user", grep="boom")["matched"] == 0
    assert [m["line"] for m in hits(find(kind="error", grep="boom"))] == [8]


# --- since --------------------------------------------------------------------------------------


def test_since_counts_from_that_instant_in_any_zone(home):
    put(home, [said("a", 1), said("b", 5), said("c", 10)])
    zoned = at(5).astimezone(timezone(timedelta(hours=1)))
    assert [m["text"] for m in hits(find(since=zoned))] == ["b", "c"]


def test_since_keeps_a_call_whose_result_came_later(home):
    put(home, [said("a", 1), call("t1", "slow", 2), result("t1", "done", 9), said("b", 10)])
    assert [m["line"] for m in hits(find(since=at(5)))] == [2, 4]


# --- pages --------------------------------------------------------------------------------------


def test_pages_give_every_hit_once_while_the_session_writes_on(home):
    lines = [said("hit %02d" % i) for i in range(50)]
    put(home, lines)
    answer = find(grep="hit")
    got = [m["text"] for m in hits(answer)]
    assert got == ["hit %02d" % i for i in range(30, 50)] and answer["matched"] == 50
    for round_ in range(1, 3):
        put(home, lines + [said("hit new")] * (3 * round_))
        answer = find(grep="hit", offset=answer["next_offset"])
        got = [m["text"] for m in hits(answer)] + got
    assert got == ["hit %02d" % i for i in range(50)] and "next_offset" not in answer


def test_pages_split_the_messages_of_one_line(home):
    put(home, [line("assistant", [text("b%02d" % i) for i in range(45)])])
    assert all_pages() == ["b%02d" % i for i in range(45)]


@pytest.mark.parametrize("limit", [1, 3, 20, 500])
def test_tail_gives_the_newest_and_never_more_than_the_cap(home, limit):
    put(home, [said("n%02d" % i) for i in range(30)])
    answer = find(limit=limit)
    assert [m["text"] for m in hits(answer)] == ["n%02d" % i for i in range(30 - min(limit, 20), 30)]
    assert answer["matched"] == 30 and "next_offset" in answer
    assert all_pages(limit=limit) == ["n%02d" % i for i in range(30)]


def test_an_offset_before_all_hits_says_so(home):
    put(home, [said("hit")])
    answer = find(grep="hit", offset=1)
    assert answer["passages"] == [] and answer["matched"] == 1 and "offset" in answer["note"]
    assert answer["searched"]["complete"] is True and "next_offset" not in answer


# --- caps ---------------------------------------------------------------------------------------


def test_a_long_hit_is_cut_around_the_match_and_context_shorter(home):
    t = tr()
    put(home, [said("A" * 5000), said("x" * 5000 + "NEEDLE" + "z" * 5000), said("B" * 5000)])
    before, hit, after = shown(find(grep="needle"))
    assert "NEEDLE" in hit["text"] and "left out]" in hit["text"]
    assert len(hit["text"]) <= t.HIT_CAP + 80
    for m in (before, after):
        assert len(m["text"]) <= t.CONTEXT_CAP + 40 and "left out]" in m["text"]


def test_an_answer_stays_in_its_budget_and_the_pages_lose_no_hit(home):
    t = tr()
    put(home, [said("hit %02d " % i + 'é"\n\x01' * 2000) for i in range(60)])
    answer = find(grep="^hit")
    assert len(json.dumps(answer["passages"], ensure_ascii=False)) <= t.SEARCH_BUDGET
    assert 1 <= len(hits(answer)) < t.SEARCH_HITS and answer["matched"] == 60 and answer["next_offset"]
    assert [x[:6] for x in all_pages(grep="^hit")] == ["hit %02d" % i for i in range(60)]


# --- what must never show or match --------------------------------------------------------------


def hidden_lines():
    return [line("assistant", [{"type": "thinking", "thinking": "HIDDEN thought", "signature": "HIDDENsig"}]),
            line("assistant", [{"type": "redacted_thinking", "data": "HIDDEN"}]),
            json.dumps({"type": "data-flow-record", "content": "HIDDEN"}),
            json.dumps({"type": "summary", "summary": "HIDDEN"}),
            json.dumps({"type": "file-history-snapshot", "snapshot": {"HIDDEN": 1}}),
            json.dumps({"type": "attachment", "attachment": {"type": "hook_output", "content": "HIDDEN"}}),
            json.dumps({"type": "system", "subtype": "local", "content": "HIDDEN"}),
            asked("HIDDEN meta", isMeta=True),
            asked("<system-reminder>HIDDEN</system-reminder>"),
            "HIDDEN no json"]


def test_thinking_and_noise_never_match_and_are_never_context(home):
    put(home, [said("needle one"), *hidden_lines(), said("needle two"),
               asked("needle <system-reminder>HIDDEN inside</system-reminder>")])
    assert find(grep="hidden")["matched"] == 0
    for answer in (find(grep="needle"), find()):
        assert "HIDDEN" not in json.dumps(answer) and len(shown(answer)) == 3


@pytest.mark.parametrize("pattern", [
    "tool_use_id", "toolUseId", "tool_result", "is_error", "timestamp", "sessionId", "parentUuid", "isApiErrorMessage",
    '"type"', "c0ffee00", "t1", r"\\n", r"\\\"", r"\\u00"])
def test_a_word_of_the_raw_json_alone_is_no_hit(home, pattern):
    extra = {"uuid": "c0ffee00-0000-4000-8000-000000000000", "sessionId": SID, "parentUuid": None}
    put(home, [line("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                   "input": {"command": 'echo "ä"\necho b'}}], **extra),
               result("t1", "ok\nfine"), said("plain\nwords", **extra)])
    assert find(grep=pattern)["matched"] == 0


def test_a_nested_tool_input_is_searched_as_it_reads(home):
    put(home, [call("t1", "", file_path="a.py", edits=[{"new_string": 'say "hi"\nbye', "replace_all": True}])])
    assert find(grep=r'\\"|\\n')["matched"] == 0
    assert find(grep='say "hi"$')["matched"] == 1 and find(grep="^bye$")["matched"] == 1
    assert find(grep="replace_all: true")["matched"] == 1


def test_the_marks_of_an_error_are_not_words_to_find(home):
    put(home, [call("t1", "x"), result("t1", "y", error=True)])
    assert find(grep="fail|error|result")["matched"] == 0


def test_umlauts_and_emoji(home):
    put(home, [said("Ärger: die Prüfung schlug fehl 🚀"), call("t1", "echo Grüße 🎉"),
               result("t1", "ü" * 3000 + " Übergang 🐙 " + "ö" * 3000)])
    assert find(grep="ärger.*PRÜFUNG")["matched"] == 1
    assert find(grep="🚀$")["matched"] == 1
    assert find(grep="grüße 🎉")["matched"] == 1
    [hit] = hits(find(grep="übergang 🐙"))
    assert "Übergang 🐙" in hit["text"]


# --- the pattern stays here ---------------------------------------------------------------------

EVIL = "nomatch$(touch PWNED1)|`touch PWNED2`|';touch PWNED3;'|> PWNED4 && \"$HOME\""


def spy_on_ssh(monkeypatch):
    from claude_code_sessions import remote

    seen, real = [], remote.run

    def run(on, argv, **kw):
        seen.append(json.dumps([argv, kw.get("stdin"), kw.get("cwd")]))
        return real(on, argv, **kw)

    monkeypatch.setattr(remote, "run", run)
    return seen


def test_a_pattern_with_shell_metacharacters_runs_nothing_and_is_not_sent(home, tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    seen = spy_on_ssh(monkeypatch)
    put(home, [said("needle")])
    assert find(grep=EVIL)["matched"] == 0
    assert seen and log.read_text(encoding="utf-8")
    for sent in (*seen, log.read_text(encoding="utf-8")):
        assert "PWNED" not in sent and "nomatch" not in sent
    assert not list(tmp_path.rglob("PWNED*")) and not list(Path.cwd().glob("PWNED*"))


def windows_remote():
    from claude_code_sessions.remote import Remote

    return Remote(host="box1", ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash="/bin/bash")


def test_a_windows_host_is_searched_and_never_gets_the_pattern(home, tmp_path, monkeypatch):
    headers = tmp_path / "headers"
    monkeypatch.setenv("FAKE_SSH_HEADERS", str(headers))
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    put(home, [said("before"), said("Zebramuster ü 🚀"), said("after")])
    answer = tr().search(windows_remote(), info(), grep="zebramuster ü")
    assert [m["text"] for m in shown(answer)] == ["before", "Zebramuster ü 🚀", "after"]
    assert answer["searched"]["complete"] is True
    sent = headers.read_bytes().splitlines()
    assert sent
    for header in sent:
        assert "zebramuster" not in " ".join(winboot.decode_header(header)).lower()


# --- the pattern itself -------------------------------------------------------------------------


@pytest.fixture
def children(monkeypatch):
    """Every process started during the test."""
    made = []

    class Recorded(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(subprocess, "Popen", Recorded)
    return made


def test_a_catastrophic_pattern_ends_in_time_and_leaves_no_process(home, monkeypatch, children):
    t = tr()
    monkeypatch.setattr(t, "GREP_TIMEOUT_S", 1.5)
    put(home, [said("a" * 60 + "!")])
    started = time.monotonic()
    with pytest.raises(t.PatternError, match="1.5s"):
        find(grep="(a+)+$")
    assert time.monotonic() - started < 10
    assert len(children) >= 2, "ssh and the search's own process"
    assert [p.returncode for p in children if p.returncode is None] == []


@pytest.mark.parametrize("pattern", ["(a", "[", "*a", "(?<=a+)b", "a{99999999999}", "(" * 250 + ")" * 250])
def test_a_pattern_that_does_not_compile_is_refused(home, pattern):
    put(home, [said("a")])
    try:
        find(grep=pattern)
    except tr().PatternError as exc:
        assert "regex" in str(exc)
    else:
        assert pattern.startswith("(("), "only the deep nesting may compile"


def test_a_bad_pattern_is_refused_with_nothing_to_search(home):
    put(home, [])
    with pytest.raises(tr().PatternError):
        find(grep="(a")


def test_the_pattern_has_at_most_500_characters(home):
    put(home, [said("x" * 500)])
    assert find(grep="x" * 500)["matched"] == 1
    with pytest.raises(tr().PatternError, match="500"):
        find(grep="x" * 501)


# --- what was not searched is said ----------------------------------------------------------------


def test_older_parts_that_were_not_searched_are_said(home, monkeypatch):
    monkeypatch.setattr(tr(), "SEARCH_BYTES", 3000)
    put(home, [said("old needle ü", 1)] + [said("filler ü %d" % i, 2 + i // 10) for i in range(100)])
    answer = find(grep="needle")
    assert answer["matched"] == 0 and answer["searched"]["complete"] is False
    assert "not searched" in answer["note"] and answer["searched"]["from"] > at(2).isoformat()
    assert hits(find())[-1]["line"] == 101 and find()["searched"]["complete"] is False
    assert find(since=at(1))["searched"]["complete"] is False
    assert find(since=at(11) + timedelta(seconds=30))["searched"]["complete"] is True


def test_an_overlong_line_is_said_to_be_unsearched(home):
    put(home, [said("needle" + "x" * 300_000), json.dumps({"type": "attachment", "x": "y" * 300_000}), said("b")])
    answer = find(grep="needle")
    assert answer["matched"] == 0 and answer["searched"]["complete"] is False
    assert "1 transcript line was over 256 KB not read" in answer["note"]


@pytest.mark.parametrize("beyond", range(5))
def test_a_cut_anywhere_at_the_end_of_an_overlong_line_is_said(home, monkeypatch, beyond):
    """The host sends that line's length: here it ends in 0, and `beyond` bytes of the line arrive."""
    size = len(said("needle" + "x" * 300_000))
    put(home, [said("needle" + "x" * (300_000 + -size % 10)), said("b")])
    monkeypatch.setattr(tr(), "SEARCH_BYTES", len("2 " + said("b") + "\n") + beyond)
    answer = find(grep="needle")
    assert answer["matched"] == 0 and answer["searched"]["complete"] is False, answer


@pytest.mark.parametrize("depth", [3000, 100_000])
def test_a_line_nested_too_deep_is_said_to_be_unsearched(home, depth):
    deep = call("t1", "", deep=0).replace('"deep": 0', '"deep": ' + "[" * depth + '"needle"' + "]" * depth)
    put(home, [said("needle a"), deep, said("needle b")])
    answer = find(grep="needle")
    assert [h["line"] for h in hits(answer)] == [1, 3] and answer["searched"]["complete"] is False
    assert "1 transcript line was nested too deeply" in answer["note"]


SUBAGENT_FILES = ["subagents/agent-a1.jsonl", "subagents/workflows/wf_1/agent-a2.jsonl"]


def put_beside(home, name, cwd_dir=DIR):
    """A file in the folder Claude Code keeps beside the session's transcript."""
    path = transcript_file(home, cwd_dir).with_suffix("") / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(call("s1", "git push origin main") + "\n", encoding="utf-8", newline="\n")


def assert_subagents_unsearched(answer):
    assert answer["matched"] == 0 and answer["searched"]["complete"] is False
    assert "subagents" in answer["note"] and "not searched" in answer["note"]


@pytest.mark.parametrize("name", SUBAGENT_FILES)
def test_the_steps_of_subagents_are_said_to_be_unsearched(home, name):
    put(home, [said("an agent did it")])
    put_beside(home, name)
    assert_subagents_unsearched(find(grep="git push"))


def test_subagents_are_seen_beside_a_transcript_under_another_project_folder(home):
    worktree = DIR + "--claude-worktrees-w1"
    transcript_file(home, worktree).write_text(said("an agent did it") + "\n", encoding="utf-8")
    put_beside(home, SUBAGENT_FILES[0], worktree)
    assert_subagents_unsearched(find(grep="git push"))


def test_subagents_on_a_windows_host_are_said_to_be_unsearched(home, monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    put(home, [said("an agent did it")])
    put_beside(home, SUBAGENT_FILES[0])
    assert_subagents_unsearched(tr().search(windows_remote(), info(), grep="git push"))


def test_subagents_and_an_older_part_are_both_said(home, monkeypatch):
    monkeypatch.setattr(tr(), "SEARCH_BYTES", 3000)
    put(home, [said("filler %d" % i) for i in range(100)])
    put_beside(home, SUBAGENT_FILES[0])
    answer = find(grep="git push")
    assert_subagents_unsearched(answer)
    assert "what is older was not searched" in answer["note"]


def test_a_session_folder_without_subagent_conversations_is_complete(home):
    put(home, [said("a")])
    put_beside(home, "tool-results/x.jsonl")
    put_beside(home, "subagents/agent-a1.meta.json")
    transcript_file(home).with_name("another-session").joinpath("subagents").mkdir(parents=True)
    transcript_file(home).with_name("another-session").joinpath("subagents/agent-b.jsonl").write_text("{}\n")
    answer = find(grep="git push")
    assert answer["searched"]["complete"] is True and "note" not in answer


def test_a_half_written_last_line_waits_and_an_empty_file_is_complete(home):
    put(home, [said("a")], tail=said("half"))
    assert find()["matched"] == 1
    put(home, [])
    answer = find(grep="x")
    assert answer["matched"] == 0 and answer["passages"] == [] and answer["searched"]["complete"] is True


# --- errors -------------------------------------------------------------------------------------


def test_a_missing_transcript_is_an_error(home):
    with pytest.raises(tr().TranscriptError, match="aaaa1111"):
        find(grep="x")


def test_an_unreadable_transcript_is_an_error(home):
    transcript_file(home).mkdir()
    with pytest.raises(tr().TranscriptError):
        find(grep="x")


def test_a_filter_that_fails_on_the_host_is_an_error_not_no_match(home, monkeypatch):
    t = tr()
    put(home, [said("needle")])
    monkeypatch.setattr(t, "_SEARCH_LINES", t._SEARCH_LINES.replace("awk -v", "no-such-awk -v"))
    with pytest.raises(t.TranscriptError):
        find(grep="needle")


def test_the_transcript_is_found_under_another_project_folder(home):
    transcript_file(home, "-srv-work-my-proj--worktree").write_text(said("needle") + "\n", encoding="utf-8")
    assert find(grep="needle")["matched"] == 1


# --- the tool -----------------------------------------------------------------------------------


@pytest.fixture
def tool(home, tmp_path, monkeypatch):
    from claude_code_sessions import sessions, tools

    monkeypatch.setattr(sessions, "list_sessions", lambda remote: [info()])
    registry = tmp_path / "hosts.yaml"
    registry.write_text("hosts:\n  box1: {commands: [claude]}\n", encoding="utf-8")
    deps = tools.Deps(hermes=SimpleNamespace(state={}), registry_path=registry, remote=lambda alias: make_remote())

    def ask(**args):
        return json.loads(tools.claude_sessions({"action": "result", "host": "box1", "session": "aaaa1111", **args}, deps))

    return ask


def test_without_filters_the_answer_is_as_before(home, tool):
    put(home, [said("a", 1), said("b", 2), said("c", 3), said("d", 4)])
    today = {"status": "ok", "host": "box1", "id": "aaaa1111", "name": None, "replies": ["b", "c", "d"]}
    assert tool() == today
    assert tool(grep="", kind=None, tail=None, since="", offset=None) == today


@pytest.mark.parametrize("args", [{"grep": "b"}, {"kind": "assistant"}, {"tail": 1}, {"since": "2026-12-20T10:02:00Z"},
                                  {"offset": 10**9}])
def test_each_filter_alone_searches(home, tool, args):
    put(home, [said("a", 1), said("b", 2)])
    answer = tool(**args)
    assert answer["status"] == "ok" and "replies" not in answer
    assert (answer["host"], answer["id"], answer["name"]) == ("box1", "aaaa1111", None)
    assert hits(answer) and hits(answer)[-1]["text"] == "b"


def test_tail_offset_and_since_of_the_tool(home, tool):
    put(home, [said("a", 1), said("b", 9)])
    first = tool(tail=1)
    assert first["matched"] == 2 and [m["text"] for m in hits(first)] == ["b"]
    assert [m["text"] for m in hits(tool(tail=1, offset=first["next_offset"]))] == ["a"]
    assert [m["text"] for m in hits(tool(since="2026-12-20T11:05:00+01:00"))] == ["b"]


@pytest.mark.parametrize("name,value", [
    ("since", "2026-12-20T10:00:00"), ("since", "2026-12-20"), ("since", "yesterday"), ("since", 5),
    ("kind", "thinking"), ("kind", ["error"]), ("tail", 0), ("tail", -1), ("tail", True), ("tail", "3"), ("tail", 1.5),
    ("offset", 0), ("offset", -1), ("offset", "1000"), ("grep", "("), ("grep", 5), ("grep", "x" * 501)])
def test_a_bad_filter_is_rejected_and_named(home, tool, name, value):
    put(home, [said("a")])
    answer = tool(**{name: value})
    assert answer["status"] == "rejected" and name in answer["error"], answer


def test_a_missing_transcript_answers_the_same_with_a_filter(home, tool):
    plain, searched = tool(), tool(grep="x")
    assert plain["status"] == searched["status"] == "error"
    for answer in (plain, searched):
        assert "cannot read transcript of session aaaa1111" in answer["error"] and "passages" not in answer


def test_the_schema_offers_the_filters_and_requires_none_of_them():
    from claude_code_sessions import tools

    schema = tools.SCHEMAS["claude_sessions"]
    props = schema["parameters"]["properties"]
    assert {n: props[n]["type"] for n in ("grep", "kind", "tail", "since", "offset")} == {
        "grep": "string", "kind": "string", "tail": "integer", "since": "string", "offset": "integer"}
    assert sorted(props["kind"]["enum"]) == ["assistant", "error", "tool_call", "user"]
    assert all(props[n]["description"].startswith("result:") for n in ("grep", "kind", "tail", "since", "offset"))
    assert str(tr().SEARCH_HITS) in props["tail"]["description"]
    assert schema["parameters"].get("required") == ["action"]
    assert "searches its whole conversation" in schema["description"]


def test_the_skills_search_examples_are_valid_and_do_what_it_says(home):
    body = SKILL_MD.read_text(encoding="utf-8")
    patterns = re.findall(r'grep: "([^"]*)"', body)
    assert len(patterns) >= 2 and set(re.findall(r'kind: "(\w+)"', body)) <= set(tr().SEARCH_KINDS)
    failed = next(p for p in patterns if "FAILED" in p)
    put(home, [said("12 passed"), call("t1", "cargo test"), result("t1", "test result: ok. 12 passed; 0 failed")])
    assert find(grep=failed)["matched"] == 0
    put(home, [said("FAILED tests/test_x.py::test_a"), said("2 failed, 10 passed")])
    assert find(grep=failed)["matched"] == 2
    put(home, [call("t1", "git push origin main"), said("I will not push")])
    assert find(kind="tool_call", grep=next(p for p in patterns if "push" in p))["matched"] == 1
    for word in ("`since`", "`next_offset`", "`offset`", "`searched.complete`", "`note`", "secrets"):
        assert word in body, word

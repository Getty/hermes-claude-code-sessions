"""A session's conversation read from its transcript, growing (card k108, docs/architecture.md 6.9
"Mitlesen"). The step beyond `transcript.read_result`'s "last replies": every user and assistant text
and every tool call by name, each with its line number, and a mark to read on from.

ssh is replaced by tests/fake_ssh (and tests/fake_ssh_windows for one test), which runs the command
locally with HOME in tmp_path; the transcript is a hand-written file under
`<home>/.claude/projects/<dir>/<sessionId>.jsonl`. No Claude Code session is started. The module is
imported inside each test: a missing function must fail the tests, not skip them.

Decisions of the test writer (not of the maintainer); the worker takes these names and shapes:
- `transcript.read_entries(remote, session, after=None) -> {"entries": [...], "mark": int, "reset": bool}`;
  `session` is a `SessionInfo` (cwd and sessionId taken from it, the sessionId checked like
  `_checked_uuid` before any ssh, a missing cwd a ValueError); a transcript that cannot be read raises
  `TranscriptError`, like `read_result`; a negative `after` is a ValueError (before any ssh).
- An entry is a dict. `{"line": N, "kind": "user" | "assistant", "text": str}` for text, and
  `{"line": N, "kind": "tool", "name": str}` for a tool call: nothing else in it (no input, no result).
  `line` is the 1-based physical line of the transcript file. Entries come in file order (a line with
  several blocks gives its entries in block order, all with that line).
- Conversation: a `user` line whose message content is a string, or text blocks (joined with a newline);
  an `assistant` line's `text` blocks (one entry each) and `tool_use` blocks (one entry each, `name`
  only). Everything else is skipped: tool results (user lines with `tool_result` blocks), `isMeta` user
  lines, `thinking`, `summary`, `system`, `attachment` and every other line type, lines that are not
  JSON or not an object, empty text.
- `mark` is the number of complete lines (ended by a newline) the read went through, entries or noise.
  A last line without a newline may be half written: it is not read and not counted; the next read
  from the mark gets it whole.
- No `after`: the last 200 entries (all of them when fewer), however many noise lines lie between.
  `after=N`: only entries with `line > N`, `reset` False. `after` larger than the number of complete
  lines (the file was replaced or shrank): `reset` True and the same answer as no `after` (last 200).
  `after` equal to the line count: no entries, `reset` False, the same mark.

Not exercised on Windows (one test plays the Windows protocol through tests/fake_ssh_windows).
"""
import json
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TESTS))
FAKE_SSH = str(TESTS / "fake_ssh")
FAKE_SSH_WINDOWS = str(TESTS / "fake_ssh_windows")
HOST = "box1"
SID = "0f8fad5b-d9cb-469f-a165-70867728950e"
CWD = "/srv/work/my.proj"
DIR = "-srv-work-my-proj"
SECRET_CMD = "SECRET-COMMAND-4711"
SECRET_OUT = "SECRET-RESULT-4711"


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


def user(content):
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}})


def assistant(*blocks):
    return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}})


def text(t):
    return {"type": "text", "text": t}


def tool_use(name="Bash", **inp):
    return {"type": "tool_use", "id": "t1", "name": name, "input": inp or {"command": SECRET_CMD}}


def tool_result(t=SECRET_OUT):
    return json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": t}]}})


def noise(n=1):
    return [json.dumps({"type": "system", "content": "n%d" % i}) for i in range(n)]


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    return h


def transcript_file(home, cwd_dir=DIR, sid=SID):
    d = home / ".claude" / "projects" / cwd_dir
    d.mkdir(parents=True, exist_ok=True)
    return d / (sid + ".jsonl")


def write(home, lines, **kw):
    path = transcript_file(home, **kw)
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def append(path, lines):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("".join(line + "\n" for line in lines))


def read(after=None, **kw):
    return tr().read_entries(make_remote(), info(**kw), after)


# --- what a conversation is -----------------------------------------------------------------


def test_the_conversation_is_user_text_assistant_text_and_tool_calls_by_name_with_their_lines(home):
    write(home, [
        user("Fix the build"),                                       # 1
        assistant(text("I will look at it.")),                       # 2
        assistant(tool_use("Bash")),                                 # 3
        tool_result(),                                               # 4
        assistant(text("It was the lockfile.")),                     # 5
    ])

    got = read()

    assert set(got) == {"entries", "mark", "reset"}
    assert got["entries"] == [
        {"line": 1, "kind": "user", "text": "Fix the build"},
        {"line": 2, "kind": "assistant", "text": "I will look at it."},
        {"line": 3, "kind": "tool", "name": "Bash"},
        {"line": 5, "kind": "assistant", "text": "It was the lockfile."},
    ]
    assert got["mark"] == 5 and got["reset"] is False


def test_a_tool_call_carries_its_name_and_never_its_input_or_result(home):
    write(home, [assistant(tool_use("Edit", file_path="/etc/x", old_string=SECRET_CMD)), tool_result()])

    got = read()

    assert got["entries"] == [{"line": 1, "kind": "tool", "name": "Edit"}]
    assert SECRET_CMD not in json.dumps(got) and SECRET_OUT not in json.dumps(got)


def test_user_text_as_text_blocks_is_one_entry_and_a_string_stays_as_it_is(home):
    write(home, [user([text("first part"), text("second part")]), user("  keeps\nits  newline ")])

    assert [e["text"] for e in read()["entries"]] == ["first part\nsecond part", "  keeps\nits  newline "]


def test_physical_line_numbers_count_blank_and_unparsable_lines(home):
    write(home, ["", "not json {", user("hello"), "", assistant(text("hi"))])

    got = read()

    assert [(e["line"], e["text"]) for e in got["entries"]] == [(3, "hello"), (5, "hi")]
    assert got["mark"] == 5


def test_noise_is_skipped(home):
    write(home, [
        json.dumps({"type": "summary", "summary": "a summary", "leafUuid": "x"}),
        json.dumps({"type": "system", "content": "a system line"}),
        json.dumps({"type": "attachment", "attachment": {"type": "text", "text": "an attachment"}}),
        json.dumps({"type": "file-history-snapshot", "snapshot": {}}),
        json.dumps({"type": "user", "isMeta": True, "message": {"role": "user", "content": "a meta line"}}),
        tool_result("a tool result"),
        assistant({"type": "thinking", "thinking": "private thoughts", "signature": "x"}),
        assistant(text("")),
        assistant(text("   ")),
        json.dumps([1, 2, 3]), json.dumps("a string"), "null", "{broken",
        json.dumps({"type": "user"}), json.dumps({"type": "assistant", "message": "odd"}),
        user("the one user text"),
    ])

    got = read()

    assert got["entries"] == [{"line": 16, "kind": "user", "text": "the one user text"}]
    assert got["mark"] == 16


def test_a_line_with_text_and_a_tool_call_gives_both_in_block_order_with_the_same_line(home):
    write(home, [assistant(text("before"), tool_use("Read"), text("after"))])

    assert read()["entries"] == [
        {"line": 1, "kind": "assistant", "text": "before"},
        {"line": 1, "kind": "tool", "name": "Read"},
        {"line": 1, "kind": "assistant", "text": "after"},
    ]


def test_text_with_markup_and_non_ascii_comes_back_as_it_was_written(home):
    hostile = '<img src=x onerror=alert(1)> [x](http://evil.example) ![i](http://evil.example/p.png) Gr\u00fc\u00dfe \u2603'
    write(home, [user(hostile)])

    assert read()["entries"] == [{"line": 1, "kind": "user", "text": hostile}]


# --- the last 200, and the mark ---------------------------------------------------------------


def long_file(home, pairs, noise_per=9):
    """`pairs` user+assistant pairs, each entry followed by `noise_per` noise lines."""
    lines = []
    for i in range(pairs):
        lines.append(user("q%d" % i))
        lines += noise(noise_per)
        lines.append(assistant(text("a%d" % i)))
        lines += noise(noise_per)
    return write(home, lines), lines


def test_a_first_read_returns_the_last_200_entries_however_much_noise_lies_between(home):
    _path, lines = long_file(home, 115)   # 230 entries over 2300 lines

    got = read()

    assert len(got["entries"]) == 200
    assert [e["text"] for e in got["entries"]][-2:] == ["q114", "a114"]
    assert got["entries"][0]["text"] == "q15"          # 230 - 200 = 30 entries dropped = 15 pairs
    assert [e["line"] for e in got["entries"]] == sorted(e["line"] for e in got["entries"])
    assert got["mark"] == len(lines) == 2300 and got["reset"] is False


def test_fewer_than_200_entries_are_all_returned(home):
    write(home, [user("one"), assistant(text("two"))])

    assert [e["text"] for e in read()["entries"]] == ["one", "two"]


def test_a_read_from_the_mark_returns_only_what_came_after(home):
    path = write(home, [user("q"), assistant(text("a1"))])
    first = read()

    append(path, [assistant(tool_use("Bash")), tool_result(), assistant(text("a2"))])
    second = read(first["mark"])

    assert first["mark"] == 2
    assert second["entries"] == [{"line": 3, "kind": "tool", "name": "Bash"},
                                 {"line": 5, "kind": "assistant", "text": "a2"}]
    assert second["mark"] == 5 and second["reset"] is False


def test_a_read_from_the_mark_with_nothing_new_returns_nothing_and_the_same_mark(home):
    write(home, [user("q"), assistant(text("a"))])
    first = read()

    again = read(first["mark"])

    assert again == {"entries": [], "mark": first["mark"], "reset": False}


def test_noise_after_the_mark_moves_the_mark_without_entries(home):
    path = write(home, [user("q")])
    first = read()
    append(path, noise(3))

    got = read(first["mark"])

    assert got == {"entries": [], "mark": 4, "reset": False}


def test_a_mark_in_the_middle_returns_the_entries_after_it(home):
    write(home, [user("q1"), assistant(text("a1")), user("q2"), assistant(text("a2"))])

    assert [e["text"] for e in read(2)["entries"]] == ["q2", "a2"]


def test_reading_on_in_steps_gives_every_entry_once(home):
    path = write(home, [user("q0")])
    seen, mark = [], None
    for i in range(1, 6):
        got = read(mark)
        seen += [e["line"] for e in got["entries"]]
        mark = got["mark"]
        append(path, noise(i) + [assistant(text("a%d" % i))])
    seen += [e["line"] for e in read(mark)["entries"]]

    assert seen == sorted(set(seen)) and len(seen) == 6, seen


def test_a_mark_past_the_end_says_reset_and_returns_a_fresh_tail(home):
    write(home, [user("q"), assistant(text("a"))])

    got = read(500)

    assert got["reset"] is True
    assert [e["text"] for e in got["entries"]] == ["q", "a"]
    assert got["mark"] == 2


def test_a_reset_tail_is_capped_at_200_too(home):
    long_file(home, 115)

    got = read(99999)

    assert got["reset"] is True and len(got["entries"]) == 200 and got["mark"] == 2300


def test_an_empty_transcript_has_no_entries_and_mark_zero_and_reads_on_from_zero(home):
    path = write(home, [])

    first = read()
    append(path, [user("q"), assistant(text("a"))])
    second = read(first["mark"])

    assert first == {"entries": [], "mark": 0, "reset": False}
    assert [e["text"] for e in second["entries"]] == ["q", "a"] and second["reset"] is False


def test_a_half_written_last_line_is_not_read_and_comes_whole_with_the_next_read(home):
    path = write(home, [user("q")])
    whole = assistant(text("a long answer that is still being written"))
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(whole[:40])                      # no newline: the writer is in the middle of the line

    first = read()
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(whole[40:] + "\n")
    second = read(first["mark"])

    assert [e["text"] for e in first["entries"]] == ["q"] and first["mark"] == 1
    assert second["entries"] == [{"line": 2, "kind": "assistant", "text": "a long answer that is still being written"}]
    assert second["mark"] == 2


# --- where it reads from, and what it refuses before ssh ---------------------------------------


def test_the_transcript_is_the_one_of_the_sessions_folder_and_uuid(home):
    other = "11111111-2222-4333-8444-555555555555"
    write(home, [user("mine")])
    write(home, [user("another session of the folder")], sid=other)
    write(home, [user("a session of another folder")], cwd_dir="-srv-work-other")

    assert [e["text"] for e in read()["entries"]] == ["mine"]


def test_a_cwd_with_shell_characters_names_the_sanitised_folder_and_nothing_else(home, tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    write(home, [user("found")], cwd_dir="-srv-a-b---x-")

    got = read(cwd="/srv/a;b $(x)")

    assert [e["text"] for e in got["entries"]] == ["found"]
    assert ".claude/projects/-srv-a-b---x-/%s.jsonl" % SID in log.read_text()


def test_the_read_goes_through_the_ssh_layer_to_the_given_host(home, tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    write(home, [user("q")])

    read()

    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert calls and all(HOST in c for c in calls)
    assert any(".claude/projects/%s/%s.jsonl" % (DIR, SID) in " ".join(c) for c in calls)


@pytest.mark.parametrize("bad", ["../../etc/passwd", "abc", SID + "; true", "", None])
def test_a_session_id_that_is_not_a_uuid_is_refused_before_ssh(home, tmp_path, monkeypatch, bad):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))

    with pytest.raises(ValueError):
        read(session_id=bad)

    assert not log.exists()


def test_a_session_without_a_cwd_is_refused_before_ssh(home, tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))

    with pytest.raises(ValueError):
        read(cwd=None)

    assert not log.exists()


@pytest.mark.parametrize("after", [-1, -100])
def test_a_negative_mark_is_refused_before_ssh(home, tmp_path, monkeypatch, after):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    write(home, [user("q")])

    with pytest.raises(ValueError):
        read(after)

    assert not log.exists()


def test_a_transcript_that_does_not_exist_is_an_error_not_an_empty_conversation(home):
    with pytest.raises(tr().TranscriptError):
        read()


def test_a_host_that_does_not_answer_is_a_remote_error(home, monkeypatch):
    from claude_code_sessions.remote import RemoteError

    monkeypatch.setenv("FAKE_SSH_MODE", "refused")

    with pytest.raises(RemoteError):
        read()


def test_a_windows_host_reads_the_folder_named_after_its_drive_path(home, monkeypatch):
    from claude_code_sessions.remote import Remote

    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    write(home, [user("hello from windows"), assistant(text("hi"))], cwd_dir="C--Users-me-my-proj")
    remote = Remote(host="win1", ssh=(FAKE_SSH_WINDOWS,), os="windows", bash="/bin/bash")

    got = tr().read_entries(remote, info(cwd="C:\\Users\\me\\my proj"), None)

    assert [e["text"] for e in got["entries"]] == ["hello from windows", "hi"] and got["mark"] == 2

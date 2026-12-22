"""A session's conversation read from its transcript, growing (card k108, docs/architecture.md 6.9
"Mitlesen"), reworked by card k131 (k128 part 3): the last 100 MESSAGES, clean. This file holds the
window, the mark and the line/ssh behaviour; what a line becomes (kinds, hidden noise, caps) is in
tests/unit/test_transcript_messages.py.

ssh is replaced by tests/fake_ssh (and tests/fake_ssh_windows for one test), which runs the command
locally with HOME in tmp_path; the transcript is a hand-written file under
`<home>/.claude/projects/<dir>/<sessionId>.jsonl`. No Claude Code session is started. The module is
imported inside each test: a missing function must fail the tests, not skip them.

Decisions of the test writer (not of the maintainer); the worker takes these names and shapes. They
replace the k108 decisions where they differ (200 entries -> 100 messages, a tool call by name only ->
the model of k131, `{"entries", "mark", "reset"}` -> plus `omitted`):
- `transcript.read_entries(remote, session, after=None, messages=10) -> {"entries": [...], "mark": int,
  "reset": bool, "omitted": bool, "more": bool}` (k142: `messages` counts the page's units,
  tests/unit/test_transcript_units.py; the "last 100 messages" claims here are those of `messages=100`); `session` is a `SessionInfo` (cwd and sessionId taken from it, the sessionId checked
  like `_checked_uuid` before any ssh, a missing cwd a ValueError); a transcript that cannot be read
  raises `TranscriptError`, like `read_result`; a negative `after` is a ValueError (before any ssh).
- Module constant `transcript.LAST_MESSAGES = 100` (replaces `LAST_ENTRIES = 200`).
- An entry is a dict with `line` (the 1-based physical line of the file) and `kind`; the kinds and their
  fields are in test_transcript_messages.py. Entries come in file order (a line with several blocks gives
  its entries in block order, all with that line).
- A MESSAGE is an entry that is not a `result` whose `tool` call (`toolUseId` = the call's `id`) is in the
  same answer. A first read (no `after`, or a reset) returns the last LAST_MESSAGES messages and every
  `result` of a tool call in them; a `result` whose call is not in the answer is not returned (the answer
  never starts with a result whose call was cut off). `omitted` is True when messages older than the
  answer exist (a first read or a reset that left some out), False when the answer reaches back to the
  file's first message, however many noise lines lie before it, and False on every read from a mark.
- `mark` is the number of complete lines (ended by a newline) the read went through, entries or noise.
  A last line without a newline may be half written: it is not read and not counted; the next read
  from the mark gets it whole.
- `after=N`: only entries with `line > N`, `reset` False, no cap on the count; a `result` whose call is
  older comes alone (the page pairs it by `toolUseId`). `after` larger than the number of complete
  lines (the file was replaced or shrank): `reset` True and the same answer as no `after`.
  `after` equal to the line count: no entries, `reset` False, the same mark.

Decisions [Vorschlag, k128] of the main agent, card k131 review round (tests of the test writer):
- Read from the mark is bounded. When more than LAST_MESSAGES (100) messages, or more than MAX_WINDOW
  (16000) lines, lie past the mark, the answer is a reset: `reset` True, the last 100 messages as a first
  read gives them, `omitted` True, `mark` at the end of the file. Fewer (100 messages exactly, 16000 lines
  exactly): as before, only what came after, `reset` False, `omitted` False. A read from the mark whose
  lines are many does not send them all over ssh (tests/unit/test_transcript_messages.py, "bounded").
  This replaces the k108 rule "a read from a mark has no cap" (test_a_read_from_a_mark_has_no_cap_of_100
  became ..._up_to_100_messages_...).
- Every answer has a byte budget, ANSWER_BUDGET: tests/unit/test_transcript_messages.py.

Not exercised on Windows (one test plays the Windows protocol through tests/fake_ssh_windows).
"""
import json
import sys
from pathlib import Path

import pytest

from fakes import FAKE_SSH_WINDOWS_WORDS, FAKE_SSH_WORDS

TESTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TESTS))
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

    return Remote(host=HOST, ssh=FAKE_SSH_WORDS)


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


def read(after=None, messages=None, **kw):
    given = {} if messages is None else {"messages": messages}   # None: the default of read_entries
    return tr().read_entries(make_remote(), info(**kw), after, **given)


def read100(after=None):
    """The largest read: the old last-100-messages window."""
    return read(after, messages=100)


# --- what a conversation is -----------------------------------------------------------------


def test_the_conversation_is_user_text_assistant_text_tool_calls_and_their_results_with_their_lines(home):
    write(home, [
        user("Fix the build"),                                       # 1
        assistant(text("I will look at it.")),                       # 2
        assistant(tool_use("Bash", command="make")),                 # 3
        tool_result(),                                               # 4
        assistant(text("It was the lockfile.")),                     # 5
    ])

    got = read()

    assert set(got) == {"entries", "mark", "reset", "omitted", "more"}
    assert got["more"] is False
    assert [(e["line"], e["kind"]) for e in got["entries"]] == [
        (1, "user"), (2, "assistant"), (3, "tool"), (4, "result"), (5, "assistant")]
    assert got["entries"][0]["text"] == "Fix the build"
    assert got["entries"][2]["name"] == "Bash" and got["entries"][2]["id"] == "t1"
    assert got["entries"][3]["toolUseId"] == "t1" and got["entries"][3]["text"] == SECRET_OUT
    assert got["mark"] == 5 and got["reset"] is False and got["omitted"] is False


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
        assistant({"type": "thinking", "thinking": "private thoughts", "signature": "x"}),
        assistant(text("")),
        assistant(text("   ")),
        json.dumps([1, 2, 3]), json.dumps("a string"), "null", "{broken",
        json.dumps({"type": "user"}), json.dumps({"type": "assistant", "message": "odd"}),
        user("the one user text"),
    ])

    got = read()

    assert got["entries"] == [{"line": 15, "kind": "user", "text": "the one user text"}]
    assert got["mark"] == 15


def test_a_line_with_text_and_a_tool_call_gives_both_in_block_order_with_the_same_line(home):
    write(home, [assistant(text("before"), tool_use("Read", file_path="/a"), text("after"))])

    got = read()["entries"]

    assert [(e["line"], e["kind"]) for e in got] == [(1, "assistant"), (1, "tool"), (1, "assistant")]
    assert [got[0]["text"], got[1]["name"], got[2]["text"]] == ["before", "Read", "after"]


def test_text_with_markup_and_non_ascii_comes_back_as_it_was_written(home):
    hostile = '<img src=x onerror=alert(1)> [x](http://evil.example) ![i](http://evil.example/p.png) Gr\u00fc\u00dfe \u2603'
    write(home, [user(hostile)])

    assert read()["entries"] == [{"line": 1, "kind": "user", "text": hostile}]


# --- the last 100 messages, and the mark ---------------------------------------------------------------


def long_file(home, pairs, noise_per=9):
    """`pairs` user+assistant pairs, each entry followed by `noise_per` noise lines."""
    lines = []
    for i in range(pairs):
        lines.append(user("q%d" % i))
        lines += noise(noise_per)
        lines.append(assistant(text("a%d" % i)))
        lines += noise(noise_per)
    return write(home, lines), lines


def test_the_window_is_one_hundred_messages(home):
    assert tr().LAST_MESSAGES == 100


def test_a_read_of_100_messages_returns_the_last_100_however_much_noise_lies_between(home):
    _path, lines = long_file(home, 65)   # 130 messages over 1300 lines

    got = read100()

    assert len(got["entries"]) == 100
    assert [e["text"] for e in got["entries"]][-2:] == ["q64", "a64"]
    assert got["entries"][0]["text"] == "q15"          # 130 - 100 = 30 messages dropped = 15 pairs
    assert [e["line"] for e in got["entries"]] == sorted(e["line"] for e in got["entries"])
    assert got["mark"] == len(lines) == 1300 and got["reset"] is False
    assert got["omitted"] is True


def test_exactly_100_messages_leave_nothing_out_and_the_noise_before_them_does_not_count(home):
    write(home, noise(2500) + [user("m%d" % i) for i in range(100)])

    got = read100()

    assert len(got["entries"]) == 100 and got["entries"][0]["text"] == "m0"
    assert got["omitted"] is False


def test_101_messages_read_with_100_leave_the_oldest_out_and_say_so(home):
    write(home, [user("m%d" % i) for i in range(101)])

    got = read100()

    assert [e["text"] for e in got["entries"]] == ["m%d" % i for i in range(1, 101)]
    assert got["omitted"] is True


def test_fewer_than_100_messages_are_all_returned_and_nothing_is_left_out(home):
    write(home, [user("one"), assistant(text("two"))])

    got = read()

    assert [e["text"] for e in got["entries"]] == ["one", "two"] and got["omitted"] is False


def pair(i):
    """A tool call `c<i>` and its result, two lines."""
    return [assistant({"type": "tool_use", "id": "c%d" % i, "name": "Bash", "input": {"command": "x"}}),
            json.dumps({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "c%d" % i, "content": "r%d" % i}]}})]


def test_a_result_does_not_count_as_a_message_when_its_call_is_in_the_answer(home):
    lines = [user("first")]
    for i in range(100):
        lines += pair(i)
    write(home, lines)

    got = read100()

    kinds = [e["kind"] for e in got["entries"]]
    assert kinds.count("tool") == 100 and kinds.count("result") == 100 and "user" not in kinds
    assert got["entries"][0]["kind"] == "tool" and got["entries"][0]["id"] == "c0"
    assert got["omitted"] is True


def test_the_answer_never_starts_with_a_result_whose_call_was_cut_off(home):
    call = {"type": "tool_use", "id": "cut", "name": "Bash", "input": {"command": "x"}}
    answer_of_the_call = json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "cut", "content": "orphan"}]}})
    write(home, [assistant(call), answer_of_the_call] + [user("m%d" % i) for i in range(100)])

    got = read100()

    assert [e["kind"] for e in got["entries"]] == ["user"] * 100
    assert got["entries"][0]["text"] == "m0" and got["omitted"] is True


def test_a_read_from_the_mark_returns_only_what_came_after(home):
    path = write(home, [user("q"), assistant(text("a1"))])
    first = read()

    append(path, [assistant(tool_use("Bash")), tool_result(), assistant(text("a2"))])
    second = read(first["mark"])

    assert first["mark"] == 2
    assert [(e["line"], e["kind"]) for e in second["entries"]] == [(3, "tool"), (4, "result"), (5, "assistant")]
    assert second["entries"][2]["text"] == "a2"
    assert second["mark"] == 5 and second["reset"] is False and second["omitted"] is False


def test_a_result_that_comes_after_its_call_in_a_later_read_comes_alone_with_the_id_to_pair_it(home):
    path = write(home, [user("q"), assistant(tool_use("Bash"))])
    first = read()
    append(path, [tool_result("late result")])

    second = read(first["mark"])

    assert [e["kind"] for e in first["entries"]] == ["user", "tool"]
    assert [(e["line"], e["kind"], e["toolUseId"], e["text"]) for e in second["entries"]] == [
        (3, "result", "t1", "late result")]


def test_a_read_from_a_mark_returns_what_came_after_up_to_100_messages_and_is_no_reset(home):
    path = write(home, [user("q")])
    first = read()
    append(path, [user("m%d" % i) for i in range(100)])

    second = read(first["mark"])

    assert [e["text"] for e in second["entries"]] == ["m%d" % i for i in range(100)]
    assert second["reset"] is False and second["omitted"] is False and second["mark"] == 101


def test_more_than_100_messages_past_the_mark_are_a_reset_with_the_last_100(home):
    path = write(home, [user("q")])
    first = read()
    append(path, [user("m%d" % i) for i in range(150)])

    second = read100(first["mark"])

    assert second["reset"] is True and second["omitted"] is True
    assert [e["text"] for e in second["entries"]] == ["m%d" % i for i in range(50, 150)]
    assert second["mark"] == 151


def test_101_messages_past_the_mark_are_already_a_reset(home):
    path = write(home, [user("q")])
    first = read()
    append(path, [user("m%d" % i) for i in range(101)])

    second = read100(first["mark"])

    assert second["reset"] is True and second["omitted"] is True
    assert [e["text"] for e in second["entries"]] == ["m%d" % i for i in range(1, 101)]


def test_a_call_and_its_result_do_not_count_twice_past_the_mark(home):
    path = write(home, [user("q")])
    first = read()
    lines = []
    for i in range(50):   # 50 calls and their 50 results: 50 messages
        lines += pair(i)
    append(path, lines)

    second = read(first["mark"])

    assert second["reset"] is False and second["omitted"] is False and len(second["entries"]) == 100


def test_a_read_from_the_mark_with_nothing_new_returns_nothing_and_the_same_mark(home):
    write(home, [user("q"), assistant(text("a"))])
    first = read()

    again = read(first["mark"])

    assert again == {"entries": [], "mark": first["mark"], "reset": False, "omitted": False, "more": False}


def test_noise_after_the_mark_moves_the_mark_without_entries(home):
    path = write(home, [user("q")])
    first = read()
    append(path, noise(3))

    got = read(first["mark"])

    assert got == {"entries": [], "mark": 4, "reset": False, "omitted": False, "more": False}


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
    assert got["mark"] == 2 and got["omitted"] is False


def test_a_reset_tail_is_capped_at_100_messages_and_says_what_was_left_out(home):
    long_file(home, 65)

    got = read100(99999)

    assert got["reset"] is True and len(got["entries"]) == 100 and got["mark"] == 1300
    assert got["omitted"] is True


def test_an_empty_transcript_has_no_entries_and_mark_zero_and_reads_on_from_zero(home):
    path = write(home, [])

    first = read()
    append(path, [user("q"), assistant(text("a"))])
    second = read(first["mark"])

    assert first == {"entries": [], "mark": 0, "reset": False, "omitted": False, "more": False}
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
    assert [(e["line"], e["text"]) for e in second["entries"]] == [(2, "a long answer that is still being written")]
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


@pytest.mark.parametrize("bad", ["../../etc/passwd", "abc", SID + "; true", ""])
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


def test_a_transcript_that_does_not_exist_is_marked_missing_not_an_empty_conversation(home):
    assert read() == {"entries": [], "mark": 0, "reset": False, "omitted": False, "more": False, "missing": True}


def test_a_host_that_does_not_answer_is_a_remote_error(home, monkeypatch):
    from claude_code_sessions.remote import RemoteError

    monkeypatch.setenv("FAKE_SSH_MODE", "refused")

    with pytest.raises(RemoteError):
        read()


def test_a_windows_host_reads_the_folder_named_after_its_drive_path(home, monkeypatch):
    from claude_code_sessions.remote import Remote

    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    write(home, [user("hello from windows"), assistant(text("hi"))], cwd_dir="C--Users-me-my-proj")
    remote = Remote(host="win1", ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash="/bin/bash")

    got = tr().read_entries(remote, info(cwd="C:\\Users\\me\\my proj"), None)

    assert [e["text"] for e in got["entries"]] == ["hello from windows", "hi"] and got["mark"] == 2

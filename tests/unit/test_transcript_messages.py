"""What a transcript line becomes: the message model of card k131 (k128 part 3, survey of Claude Code
2.1.337 to 2.1.353 transcripts). The window (last 100 messages), the mark and the ssh behaviour are in
tests/unit/test_transcript_entries.py, which also has the header with the shared decisions. Every line here
is synthetic: no content of a real transcript.

ssh is replaced by tests/fake_ssh (local `sh -c`, HOME in tmp_path). No Claude Code session is started.
The module is imported inside each test: a missing function or constant must fail, not skip.

Decisions of the test writer (not of the maintainer); the worker takes these shapes. Every entry also has
`line`. Strings are plain text, never markup.
- `user` {text}: a `user` line (not isMeta) with string content or text blocks (joined with a newline);
  also an `attachment` line whose attachment is `queued_command` with `commandMode` "prompt" and
  `origin` {"kind": "human"} (text = its `prompt`); a queued_command with another origin (peer, task
  notification) or another mode is hidden.
- `assistant` {text}: one entry per `text` block.
- Text shown has every `<system-reminder>...</system-reminder>` block removed and is stripped of
  surrounding whitespace; nothing left, no entry.
- `command` {name, args, output?}: a user line holding `<command-name>`, `<command-message>` and
  `<command-args>` tags (any order: skill commands have the first two swapped). `name` is the text of the
  command-name tag as written (with its slash), `args` the command-args text ("" when none).
  A `<local-command-stdout>` user line that follows (only hidden lines between) adds `output` (the stdout
  text) when it is not empty; with no output the key is absent. A stdout line with no command in the same
  read (it came in a later one) is a `notice` {text: the stdout text}; an empty one is hidden. The caveat
  line and the skill body that follow a command are isMeta lines: hidden.
- `bash` {command, output?}: `<bash-input>` (command); a following `<bash-stdout>`/`<bash-stderr>` line
  adds `output` = stdout, and stderr after it on a new line when not empty.
- `peer` {from, text}: an isMeta user line with `<cross-session-message from-name="N" ...>body</...>`;
  `from` is the `from-name` attribute (else the `from` attribute), `text` the stripped body; whatever
  precedes the tag (the preamble line) is dropped.
- `tool` {id, name, summary, input}: one per `tool_use` block. `id` the block's id; `summary` one line (no
  newline, at most `transcript.SUMMARY_CAP` = 200 characters, an ellipsis counted) from the input:
  Bash `description` else `command`; Read/Edit/Write `file_path`; Agent `description`; SendMessage `to`;
  Skill `skill`; Grep/Glob `pattern`; WebFetch `url`; WebSearch `query`; any other tool "". `input` the
  input as text (a str that holds its values, JSON text for a dict), cut at `transcript.TEXT_CAP` = 4000
  characters.
- `result` {toolUseId, text, isError}: one per `tool_result` block of a user line (a user line is a
  result line when it has any); `text` the string content, or the text blocks joined by a newline with
  `[image]` for an image block; `isError` True only when `is_error` is true. Cut at TEXT_CAP.
- A cut text (input, result, command output) keeps its first TEXT_CAP characters and then a note that
  holds the number of characters left out; the whole is at most TEXT_CAP + 200 long.
- `notice` {text}: a user line with `<task-notification>` (isMeta or not) -> "<summary> (<status>)" on
  one line; `[Request interrupted by user]` (also "... for tool use]") -> that text; a `system` line with
  subtype `compact_boundary` -> its `content` text (else "Conversation compacted"); an overlong line (see
  below) -> text that says a line was left out. A compact summary (user line with `isCompactSummary`) is
  hidden.
- Hidden: thinking blocks, isMeta lines other than peer messages, user lines holding only a
  `<system-reminder>`, attachments other than the queued_command above, `system` lines other than
  compact_boundary, every other line type, `toolUseResult` (nothing of it is returned).
- Caps are module constants: `TEXT_CAP = 4000`, `SUMMARY_CAP = 200`, `LINE_CAP = 256 * 1024` (bytes of one
  transcript line). A longer line is cut ON THE HOST, in the shell read, into a placeholder that keeps the
  line number, so it never crosses ssh: its entry is one `notice` with that line number; the mark counts it.
- Limits of card k132 (decisions of the main agent, k128): `TALK_CAP = 20000`: the text of a `user`,
  `assistant` and `peer` entry longer than that is cut to its first TALK_CAP characters plus the same cut
  note the tool texts get ("[N more characters left out]"); text up to the cap is unchanged. `MAX_WINDOW =
  16000`: a first read never asks for more than the last MAX_WINDOW lines; when 101 messages are not found
  in them and the file start is not reached it answers with what it found and `omitted` True. The JSON of
  one first answer stays under 3 MB however big the messages are.
- Decisions [Vorschlag, k128] of the main agent, card k131 review round (the test writer's tests below,
  section "card k131 review round"):
  1. A read from the mark is bounded (tests/unit/test_transcript_entries.py has the answer shapes): more than
     LAST_MESSAGES messages or more than MAX_WINDOW lines past the mark give a reset. The lines that cross
     ssh for such a read stay bounded. The test writer's bound (the main agent said "MAX_WINDOW lines at
     most"): MAX_WINDOW + FIRST_WINDOW lines of bytes over all ssh calls of the read, which leaves room for a
     first window read twice; a worker who looks at the line count before reading from the mark stays far
     under it.
  2. `ANSWER_BUDGET = 2 * 1024 * 1024`: the UTF-8 bytes of `json.dumps(answer, ensure_ascii=False)` of
     every answer (first read, reset, read from the mark). Over it the oldest messages are dropped (a call
     and its result together) until it fits and `omitted` is True; a read from the mark that would exceed
     it is a reset, since dropping from the front of an appended piece would leave a gap.
  3. No uncapped field: command `name` and peer `from` are cut to SUMMARY_CAP (at most SUMMARY_CAP + 50
     characters with an ellipsis or a note; the test writer's tolerance); command `args` and `output`, bash
     `command` and `output`, notice `text` (task-notification summary and status, compact text) to TEXT_CAP
     with the cut note of the tool texts ("[N more characters left out]").
  4. `_last_messages` drops a result whose call was left out of the window.

Not exercised on Windows.
"""
import json
import sys
from pathlib import Path

import pytest

from fakes import FAKE_SSH_WORDS

TESTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TESTS))
SID = "0f8fad5b-d9cb-469f-a165-70867728950e"
CWD = "/srv/work/my.proj"
DIR = "-srv-work-my-proj"


def tr():
    from claude_code_sessions import transcript

    return transcript


def make_remote():
    from claude_code_sessions.remote import Remote

    return Remote(host="box1", ssh=FAKE_SSH_WORDS)


def info():
    from claude_code_sessions.sessions import SessionInfo

    return SessionInfo(id="aaaa1111", session_id=SID, cwd=CWD, kind="background", name=None,
                       state=None, status=None, waiting_for=None, pid=None)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    return h


def write(home, lines):
    d = home / ".claude" / "projects" / DIR
    d.mkdir(parents=True, exist_ok=True)
    path = d / (SID + ".jsonl")
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def read(after=None):
    """With `messages=100`, the old last-100-messages window (k142; the units of a smaller `messages` are in
    test_transcript_units.py)."""
    return tr().read_entries(make_remote(), info(), after, messages=100)


def entries(home, *lines):
    write(home, list(lines))
    return read()["entries"]


def user(content, **extra):
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}, **extra})


def assistant(*blocks):
    return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}})


def text(t):
    return {"type": "text", "text": t}


def use(name="Bash", id="t1", **inp):
    return {"type": "tool_use", "id": id, "name": name, "input": inp}


def result(*blocks, id="t1", **extra):
    return json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": id, **b} for b in blocks]}, **extra})


def attachment(**att):
    return json.dumps({"type": "attachment", "attachment": att})


def only(found, kind):
    got = [e for e in found if e["kind"] == kind]
    assert len(got) == 1, found
    return got[0]


REMINDER = "<system-reminder>SECRET-REMINDER do not show</system-reminder>"


# --- user and assistant text -------------------------------------------------------------------


def test_a_system_reminder_block_is_removed_from_shown_text_and_the_rest_stays(home):
    got = entries(home, user("keep this\n" + REMINDER + "\nand this"),
                  assistant(text(REMINDER + "answer text")))

    assert [(e["kind"], e["text"]) for e in got] == [("user", "keep this\n\nand this"), ("assistant", "answer text")]


def test_a_user_line_that_is_only_a_system_reminder_is_hidden(home):
    assert entries(home, user(REMINDER), user([text(REMINDER), text("  ")]), user("real")) == [
        {"line": 3, "kind": "user", "text": "real"}]


def test_a_queued_command_of_a_human_is_a_user_message(home):
    got = entries(home, attachment(type="queued_command", prompt="typed while busy", commandMode="prompt",
                                   origin={"kind": "human"}))

    assert got == [{"line": 1, "kind": "user", "text": "typed while busy"}]


@pytest.mark.parametrize("att", [
    {"type": "queued_command", "prompt": "from a peer", "commandMode": "prompt", "origin": {"kind": "peer", "from": "x"}},
    {"type": "queued_command", "prompt": "<task-notification>x</task-notification>", "commandMode": "task-notification",
     "origin": {"kind": "task-notification", "producer": "session-task"}},
    {"type": "queued_command", "prompt": "ls", "commandMode": "bash", "origin": {"kind": "human"}},
    {"type": "todo_reminder", "content": "do the todos"},
    {"type": "file", "filename": "a.txt", "content": "file text"},
])
def test_other_attachments_are_hidden(home, att):
    assert entries(home, attachment(**att)) == []


# --- commands, bash mode, peers, notices -----------------------------------------------------


def command_line(name, args="", message=None, swapped=False):
    msg = "<command-message>%s</command-message>" % (message or name.lstrip("/"))
    nm = "<command-name>%s</command-name>" % name
    first, second = (msg, nm) if swapped else (nm, msg)
    return user("%s\n%s\n<command-args>%s</command-args>" % (first, second, args))


def caveat():
    return user("<local-command-caveat>Caveat: the messages below were generated by the user locally.</local-command-caveat>",
                isMeta=True)


def stdout(out):
    return user("<local-command-stdout>%s</local-command-stdout>" % out)


def test_a_slash_command_is_one_command_entry_and_its_caveat_is_hidden(home):
    got = entries(home, caveat(), command_line("/review", "the lockfile"))

    assert got == [{"line": 2, "kind": "command", "name": "/review", "args": "the lockfile"}]


def test_a_command_without_arguments_has_empty_args(home):
    assert entries(home, command_line("/clear"))[0]["args"] == ""


def test_a_skill_command_with_swapped_tags_is_a_command_and_its_skill_body_is_hidden(home):
    got = entries(home, command_line("/tdd", "api", swapped=True),
                  user("Base directory for this skill: /x\n# the skill body", isMeta=True))

    assert got == [{"line": 1, "kind": "command", "name": "/tdd", "args": "api"}]


def test_the_stdout_line_after_a_command_is_its_output(home):
    got = entries(home, caveat(), command_line("/context"), stdout("Context: 12 percent"))

    assert got == [{"line": 2, "kind": "command", "name": "/context", "args": "", "output": "Context: 12 percent"}]


def test_a_hidden_line_between_a_command_and_its_stdout_does_not_part_them(home):
    got = entries(home, command_line("/context"), json.dumps({"type": "system", "content": "x"}), stdout("12 percent"))

    assert got[0]["output"] == "12 percent" and len(got) == 1


def test_an_empty_stdout_adds_no_output_and_no_entry(home):
    got = entries(home, command_line("/clear"), stdout(""))

    assert got == [{"line": 1, "kind": "command", "name": "/clear", "args": ""}]


def test_a_stdout_line_read_without_its_command_is_a_notice(home):
    path = write(home, [command_line("/context")])
    first = read()
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(stdout("late output") + "\n")

    second = read(first["mark"])

    assert second["entries"] == [{"line": 2, "kind": "notice", "text": "late output"}]


def test_bash_mode_input_and_output_are_one_bash_entry(home):
    got = entries(home, user("<bash-input>ls -l</bash-input>"),
                  user("<bash-stdout>file-a\nfile-b</bash-stdout><bash-stderr>warn</bash-stderr>"))

    assert got == [{"line": 1, "kind": "bash", "command": "ls -l", "output": "file-a\nfile-b\nwarn"}]


def test_bash_mode_without_output_has_no_output_key(home):
    got = entries(home, user("<bash-input>true</bash-input>"), user("<bash-stdout></bash-stdout><bash-stderr></bash-stderr>"))

    assert got == [{"line": 1, "kind": "bash", "command": "true"}]


PREAMBLE = "A message from another Claude session, not your user:"


def peer_line(body, attrs='from="uds:/x/1.sock" from-name="p5-tickets"'):
    return user(PREAMBLE + "\n<cross-session-message %s>%s</cross-session-message>" % (attrs, body), isMeta=True)


def test_a_peer_message_is_a_peer_entry_with_the_sender_and_without_the_preamble(home):
    got = entries(home, peer_line("tests are green now"))

    assert got == [{"line": 1, "kind": "peer", "from": "p5-tickets", "text": "tests are green now"}]
    assert PREAMBLE not in json.dumps(got)


def test_a_peer_message_without_a_name_is_from_its_address(home):
    got = entries(home, peer_line("hello", attrs='from="a3abc3f1d60db90b9"'))

    assert got[0]["from"] == "a3abc3f1d60db90b9" and got[0]["text"] == "hello"


def test_other_meta_lines_are_hidden(home):
    assert entries(home, user("Base directory for this skill: /x", isMeta=True), user("hook output", isMeta=True)) == []


@pytest.mark.parametrize("meta", [{}, {"isMeta": True}])
def test_a_task_notification_is_a_one_line_notice(home, meta):
    body = ("<task-notification><task-id>b1</task-id><status>completed</status>"
            "<summary>Background command finished</summary><output-file>/tmp/x</output-file></task-notification>")

    got = entries(home, user(body, **meta))

    assert len(got) == 1 and got[0]["kind"] == "notice"
    assert "Background command finished" in got[0]["text"] and "completed" in got[0]["text"]
    assert "\n" not in got[0]["text"] and "<" not in got[0]["text"] and "/tmp/x" not in got[0]["text"]


@pytest.mark.parametrize("raw", ["[Request interrupted by user]", "[Request interrupted by user for tool use]"])
def test_an_interrupt_is_a_notice(home, raw):
    assert entries(home, user([text(raw)])) == [{"line": 1, "kind": "notice", "text": raw}]
    assert entries(home, user(raw)) == [{"line": 1, "kind": "notice", "text": raw}]


def test_a_compact_boundary_is_a_notice_and_the_compact_summary_is_hidden(home):
    got = entries(home,
                  json.dumps({"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted",
                              "compactMetadata": {"trigger": "auto", "preTokens": 190000}}),
                  user("This session is being continued from a previous conversation. SECRET-SUMMARY", isCompactSummary=True))

    assert got == [{"line": 1, "kind": "notice", "text": "Conversation compacted"}]


def test_other_system_lines_are_hidden(home):
    got = entries(home, json.dumps({"type": "system", "subtype": "turn_duration", "durationMs": 5}),
                  json.dumps({"type": "system", "subtype": "local_command", "content": "x"}),
                  json.dumps({"type": "system", "content": "plain"}), json.dumps({"type": "last-prompt"}))

    assert got == []


# --- tool calls and results ----------------------------------------------------------------


@pytest.mark.parametrize("name, inp, summary", [
    ("Bash", {"command": "make test", "description": "Run the tests"}, "Run the tests"),
    ("Bash", {"command": "make test"}, "make test"),
    ("Read", {"file_path": "/srv/a.py"}, "/srv/a.py"),
    ("Edit", {"file_path": "/srv/b.py", "old_string": "x", "new_string": "y"}, "/srv/b.py"),
    ("Write", {"file_path": "/srv/c.py", "content": "z"}, "/srv/c.py"),
    ("Agent", {"description": "Survey the files", "prompt": "long prompt"}, "Survey the files"),
    ("SendMessage", {"to": "p5-tickets", "message": "hi"}, "p5-tickets"),
    ("Skill", {"skill": "hccs-core"}, "hccs-core"),
    ("Grep", {"pattern": "def read_", "path": "/srv"}, "def read_"),
    ("Glob", {"pattern": "**/*.py"}, "**/*.py"),
    ("WebFetch", {"url": "https://example.test/page", "prompt": "p"}, "https://example.test/page"),
    ("WebSearch", {"query": "karr board"}, "karr board"),
    ("mcp__wiki__get_page", {"title": "Home"}, ""),
    ("TodoWrite", {"todos": []}, ""),
])
def test_a_tool_call_has_its_id_name_and_a_one_line_summary(home, name, inp, summary):
    got = entries(home, assistant(use(name, id="toolu_9", **inp)))

    assert len(got) == 1
    assert got[0]["kind"] == "tool" and got[0]["id"] == "toolu_9" and got[0]["name"] == name
    assert got[0]["summary"] == summary


def test_a_summary_is_one_line_and_not_longer_than_the_cap(home):
    got = entries(home, assistant(use("Bash", id="a", command="first line\nsecond line"),
                                  use("Bash", id="b", command="x" * 500)))

    assert tr().SUMMARY_CAP == 200
    assert "\n" not in got[0]["summary"] and got[0]["summary"].startswith("first line")
    assert 0 < len(got[1]["summary"]) <= 200


def test_a_tool_call_carries_its_input_as_text(home):
    got = entries(home, assistant(use("Edit", file_path="/srv/b.py", old_string="OLD-TEXT", new_string="NEW-TEXT")))

    inp = got[0]["input"]
    assert isinstance(inp, str)
    for part in ("/srv/b.py", "OLD-TEXT", "NEW-TEXT"):
        assert part in inp


def test_a_tool_input_longer_than_the_cap_is_cut_with_a_note_of_what_was_left_out(home):
    got = entries(home, assistant(use("Write", file_path="/srv/c.py", content="y" * 10000)))

    cap = tr().TEXT_CAP
    assert cap == 4000
    inp = got[0]["input"]
    assert len(inp) <= cap + 200 and len(inp) < 5000
    assert "y" * 100 in inp[:cap]


def test_a_result_is_a_result_entry_with_the_id_of_its_call(home):
    got = entries(home, result({"content": "all green"}, id="toolu_9"))

    assert got == [{"line": 1, "kind": "result", "toolUseId": "toolu_9", "text": "all green", "isError": False}]


def test_a_result_made_of_blocks_joins_the_text_and_marks_images(home):
    blocks = [text("first"), {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA" * 50}},
              text("second")]

    got = entries(home, result({"content": blocks}))

    assert got[0]["text"] == "first\n[image]\nsecond"
    assert "AAAA" not in got[0]["text"]


def test_an_error_result_says_so(home):
    got = entries(home, result({"content": "boom", "is_error": True}))

    assert got[0]["isError"] is True and got[0]["text"] == "boom"


def test_a_user_line_with_two_results_gives_two_result_entries_on_the_same_line(home):
    got = entries(home, result({"content": "one", "tool_use_id": "a"}, {"content": "two", "tool_use_id": "b"}))

    assert [(e["line"], e["toolUseId"], e["text"]) for e in got] == [(1, "a", "one"), (1, "b", "two")]


def test_a_result_longer_than_the_cap_is_cut_with_a_note_of_what_was_left_out(home):
    got = entries(home, result({"content": "r" * 10000}))

    cap = tr().TEXT_CAP
    t = got[0]["text"]
    assert t[:cap] == "r" * cap
    assert len(t) <= cap + 200
    assert "6000" in t[cap:], "the note must say how many characters were left out"


def test_a_result_with_no_content_is_still_there_to_pair_with_its_call(home):
    got = entries(home, result({"content": ""}, id="toolu_5"))

    assert got == [{"line": 1, "kind": "result", "toolUseId": "toolu_5", "text": "", "isError": False}]


def test_tool_use_result_of_a_line_is_never_returned(home):
    got = entries(home, result({"content": "shown"}, toolUseResult={"stdout": "SECRET-RAW", "stderr": "SECRET-ERR"}))

    assert "SECRET" not in json.dumps(got) and got[0]["text"] == "shown"


def test_thinking_is_hidden_and_text_around_it_stays(home):
    got = entries(home, assistant({"type": "thinking", "thinking": "SECRET-THOUGHT", "signature": "s"}, text("spoken")))

    assert got == [{"line": 1, "kind": "assistant", "text": "spoken"}]


# --- an overlong line is cut on the host -----------------------------------------------------


class Sizes:
    """The bytes that come back over the (fake) ssh, summed over every call of one test."""

    def __init__(self):
        self.total = 0
        self.biggest = 0


@pytest.fixture
def over_ssh(monkeypatch):
    from claude_code_sessions import remote

    sizes = Sizes()
    original = remote.run

    def counting(*args, **kwargs):
        done = original(*args, **kwargs)
        n = len(done.out.encode("utf-8", "replace"))
        sizes.total += n
        sizes.biggest = max(sizes.biggest, n)
        return done

    monkeypatch.setattr(remote, "run", counting)
    return sizes


HUGE = 5 * 1024 * 1024


def huge_result_line():
    return result({"content": "H" * HUGE})


def test_a_line_cap_exists_and_a_5_mb_line_does_not_cross_ssh(home, over_ssh):
    write(home, [user("before"), assistant(use("Read", file_path="/srv/big")), huge_result_line(),
                 assistant(text("after"))])

    got = read()

    assert tr().LINE_CAP == 256 * 1024
    assert over_ssh.total < 64 * 1024, "the 5 MB line (or most of it) came over ssh: %d bytes" % over_ssh.total
    assert [(e["line"], e["kind"]) for e in got["entries"]] == [(1, "user"), (2, "tool"), (3, "notice"), (4, "assistant")]
    assert got["entries"][2]["text"].strip() and "H" * 50 not in got["entries"][2]["text"]
    assert got["mark"] == 4 and got["omitted"] is False


def test_the_cut_line_is_cut_when_read_from_a_mark_too(home, over_ssh):
    path = write(home, [user("before")])
    first = read()
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(huge_result_line() + "\n" + assistant(text("after")) + "\n")
    over_ssh.total = 0

    second = read(first["mark"])

    assert over_ssh.total < 64 * 1024
    assert [(e["line"], e["kind"]) for e in second["entries"]] == [(2, "notice"), (3, "assistant")]
    assert second["mark"] == 3


def test_a_line_below_the_cap_still_comes_whole_and_its_text_is_cut_by_the_text_cap(home, over_ssh):
    write(home, [result({"content": "m" * 100_000})])

    got = read()

    assert [e["kind"] for e in got["entries"]] == ["result"]
    assert len(got["entries"][0]["text"]) <= tr().TEXT_CAP + 200
    assert over_ssh.total > 100_000, "a 100 KB line is under the cap: it travels"


# --- card k132: the first answer has an upper bound ------------------------------------------


def over_cap(n=5000):
    return "T" * (tr().TALK_CAP + n)


def test_the_talk_cap_is_20000_and_text_up_to_it_is_unchanged(home):
    assert tr().TALK_CAP == 20000
    edge = "e" * tr().TALK_CAP

    got = entries(home, user(edge), assistant(text(edge)), peer_line(edge))

    assert [e["text"] for e in got] == [edge, edge, edge]


@pytest.mark.parametrize("make, kind", [
    (lambda t: user(t), "user"),
    (lambda t: assistant(text(t)), "assistant"),
    (lambda t: peer_line(t), "peer"),
])
def test_user_assistant_and_peer_text_over_the_talk_cap_is_cut_with_a_note(home, make, kind):
    got = only(entries(home, make(over_cap(5000))), kind)

    cap = tr().TALK_CAP
    assert got["text"].startswith("T" * cap + "\n[5000 more characters left out]")
    assert len(got["text"]) <= cap + 200


def test_command_and_bash_output_stay_cut_far_below_the_talk_cap(home):
    got = entries(home, command_line("/context"), stdout("o" * 30000),
                  user("<bash-input>seq</bash-input>"), user("<bash-stdout>%s</bash-stdout>" % ("b" * 30000)))

    assert all(len(e["output"]) <= tr().TEXT_CAP + 200 for e in got)


def noise(width):
    return json.dumps({"type": "progress", "data": "n" * width})


def test_max_window_is_16000_lines():
    assert tr().MAX_WINDOW == 16000


def test_the_first_read_stops_at_max_window_lines_and_answers_with_omitted(home, over_ssh):
    width = 200
    lines = [user("early %d" % i) for i in range(3)] + [noise(width)] * 20000 + [user("late 1"), user("late 2")]
    write(home, lines)

    got = read()

    assert [e["text"] for e in got["entries"]] == ["late 1", "late 2"]
    assert got["omitted"] is True
    assert got["mark"] == len(lines)
    # the whole file is 20005 lines of over 200 bytes; at most MAX_WINDOW (16000) of them may have been sent
    assert over_ssh.total <= 16000 * (width + 64) + 4096, "more than MAX_WINDOW lines crossed ssh: %d bytes" % over_ssh.total


def test_a_read_that_finds_its_messages_within_max_window_is_not_cut_off(home):
    lines = [user("early")] + [noise(20)] * 9000 + [user("m%d" % i) for i in range(100)]
    write(home, lines)

    got = read()

    assert [e["text"] for e in got["entries"]] == ["m%d" % i for i in range(100)]
    assert got["omitted"] is True


def test_the_json_of_a_first_answer_of_the_worst_case_stays_under_3_mb(home, over_ssh):
    big = "W" * 180_000   # under LINE_CAP, far over every text cap
    lines = []
    for i in range(100):
        lines.append(user(big))
        lines.append(assistant(use("Write", id="c%d" % i, file_path="/srv/x", content=big)))
        lines.append(result({"content": big}, id="c%d" % i))
    write(home, lines)

    got = read()

    assert len(got["entries"]) > 0
    assert len(json.dumps(got)) < 3 * 1024 * 1024


# --- card k131 review round: bounded reads, the byte budget, no uncapped field -----------------------

CJK = "\u6f22"   # 3 bytes in UTF-8
BUDGET = 2 * 1024 * 1024   # transcript.ANSWER_BUDGET, said once more by the first test below


def append(path, lines):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("".join(line + "\n" for line in lines))


def size(answer):
    return len(json.dumps(answer, ensure_ascii=False).encode("utf-8"))


def test_the_answer_budget_is_2_mib():
    assert tr().ANSWER_BUDGET == 2 * 1024 * 1024


def test_a_result_whose_call_was_left_out_of_the_window_is_not_in_the_answer(home):
    lines = [assistant(use("Bash", id="gone", command="x")), user("m0"), result({"content": "ORPHAN-RESULT"}, id="gone")]
    lines += [user("m%d" % i) for i in range(1, 100)]
    write(home, lines)

    got = read()

    assert [e["kind"] for e in got["entries"]] == ["user"] * 100 and got["entries"][0]["text"] == "m0"
    assert "ORPHAN-RESULT" not in json.dumps(got) and got["omitted"] is True


def test_100_blocks_of_20000_cjk_characters_fit_the_budget_by_dropping_the_oldest(home):
    write(home, [assistant(text("%04d" % i + CJK * 20000)) for i in range(100)])

    got = read()

    assert size(got) <= BUDGET, size(got)
    assert got["omitted"] is True and 0 < len(got["entries"]) < 100
    numbers = [int(e["text"][:4]) for e in got["entries"]]
    assert numbers == list(range(100 - len(numbers), 100)), "the newest messages stay, the oldest go"
    assert got["mark"] == 100 and got["reset"] is False


def test_a_call_and_its_result_are_dropped_together_to_fit_the_budget(home):
    big = CJK * 6000   # cut to TEXT_CAP characters (12 KB) in the input and in the result
    lines = []
    for i in range(100):
        lines.append(assistant(use("Write", id="c%d" % i, file_path="/srv/x", content=big)))
        lines.append(result({"content": big}, id="c%d" % i))
    write(home, lines)

    got = read()

    calls = {e["id"] for e in got["entries"] if e["kind"] == "tool"}
    results = {e["toolUseId"] for e in got["entries"] if e["kind"] == "result"}
    assert size(got) <= BUDGET, size(got)
    assert got["omitted"] is True and calls and calls == results, (len(calls), len(results))
    assert "c99" in calls


def test_a_read_from_the_mark_that_would_exceed_the_budget_is_a_reset(home):
    path = write(home, [user("q")])
    first = read()
    append(path, [assistant(text("%04d" % i + CJK * 20000)) for i in range(60)])   # 60 messages, 3.6 MB

    second = read(first["mark"])

    assert second["reset"] is True and second["omitted"] is True
    assert size(second) <= BUDGET, size(second)
    numbers = [int(e["text"][:4]) for e in second["entries"]]
    assert numbers == list(range(60 - len(numbers), 60)) and second["mark"] == 61


def test_a_reset_answer_has_the_budget_too(home):
    write(home, [assistant(text("%04d" % i + CJK * 20000)) for i in range(100)])

    got = read(99999)

    assert got["reset"] is True and got["omitted"] is True and size(got) <= BUDGET


def test_a_read_from_the_mark_within_the_budget_stays_a_plain_append(home):
    path = write(home, [user("q")])
    first = read()
    append(path, [assistant(text("%04d" % i + CJK * 20000)) for i in range(10)])   # 0.6 MB

    second = read(first["mark"])

    assert second["reset"] is False and second["omitted"] is False and len(second["entries"]) == 10


def test_a_read_from_the_mark_past_max_window_lines_is_a_reset_and_does_not_send_them_all(home, over_ssh):
    width = 100
    path = write(home, [user("early")])
    first = read()
    append(path, [noise(width)] * 36000 + [user("late 1"), user("late 2")])
    over_ssh.total = 0

    got = read(first["mark"])

    assert got["reset"] is True and got["omitted"] is True and got["mark"] == 36003
    assert [e["text"] for e in got["entries"]] == ["late 1", "late 2"]
    limit = (tr().MAX_WINDOW + tr().FIRST_WINDOW) * (width + 64) + 4096
    assert over_ssh.total <= limit, "more than MAX_WINDOW lines crossed ssh: %d bytes" % over_ssh.total


def test_exactly_max_window_lines_past_the_mark_are_still_a_plain_read(home):
    path = write(home, [user("early")])
    first = read()
    append(path, [noise(10)] * (tr().MAX_WINDOW - 1) + [user("late")])

    got = read(first["mark"])

    assert got["reset"] is False and got["omitted"] is False and [e["text"] for e in got["entries"]] == ["late"]


HUGE_FIELD = 200_000


def cut_note(left):
    return "\n[%d more characters left out]" % left


@pytest.mark.parametrize("name, lines, field, cap", [
    ("command name", [command_line("/" + "n" * HUGE_FIELD, message="m")], ("command", "name"), "summary"),
    ("command args", [command_line("/c", "a" * HUGE_FIELD)], ("command", "args"), "text"),
    ("command output", [command_line("/c"), stdout("o" * HUGE_FIELD)], ("command", "output"), "text"),
    ("bash command", [user("<bash-input>%s</bash-input>" % ("b" * HUGE_FIELD))], ("bash", "command"), "text"),
    ("bash output", [user("<bash-input>ls</bash-input>"), user("<bash-stdout>%s</bash-stdout>" % ("o" * HUGE_FIELD))],
     ("bash", "output"), "text"),
    ("peer from", [peer_line("hi", attrs='from-name="%s"' % ("p" * HUGE_FIELD))], ("peer", "from"), "summary"),
    ("task notice summary", [user("<task-notification><summary>%s</summary><status>done</status></task-notification>"
                                  % ("s" * HUGE_FIELD))], ("notice", "text"), "text"),
    ("task notice status", [user("<task-notification><summary>ok</summary><status>%s</status></task-notification>"
                                 % ("t" * HUGE_FIELD))], ("notice", "text"), "text"),
    ("compact text", [json.dumps({"type": "system", "subtype": "compact_boundary", "content": "k" * HUGE_FIELD})],
     ("notice", "text"), "text"),
    ("tool name", [assistant(use("n" * HUGE_FIELD))], ("tool", "name"), "summary"),
    ("tool id", [assistant(use(id="i" * HUGE_FIELD))], ("tool", "id"), "summary"),
    ("result tool id", [result({"content": "ok"}, id="i" * HUGE_FIELD)], ("result", "toolUseId"), "summary"),
    ("interrupt notice", [user("[Request interrupted by user %s]" % ("z" * HUGE_FIELD))], ("notice", "text"),
     "summary"),
])
def test_no_field_of_an_entry_is_uncapped(home, name, lines, field, cap):
    kind, key = field

    got = only(entries(home, *lines), kind)[key]

    t = tr()
    if cap == "summary":
        assert len(got) <= t.SUMMARY_CAP + 50, "%s is %d characters" % (name, len(got))
    else:
        assert len(got) <= t.TEXT_CAP + 250, "%s is %d characters" % (name, len(got))
        assert "more characters left out]" in got


def test_a_capped_tool_id_still_matches_the_id_of_its_result(home):
    """k135: the page pairs a result with its call by the id, so both are cut the same way."""
    long_id = "toolu_" + "i" * HUGE_FIELD

    got = entries(home, assistant(use(id=long_id)), result({"content": "ok"}, id=long_id))

    call, answer = only(got, "tool"), only(got, "result")
    assert len(call["id"]) <= tr().SUMMARY_CAP + 50, "the id is %d characters" % len(call["id"])
    assert answer["toolUseId"] == call["id"], "the result no longer finds its call"

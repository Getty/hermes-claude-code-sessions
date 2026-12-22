"""`messages` and `more` of a transcript read (card k142, docs/architecture.md 6.11 "Die letzten 10
Nachrichten"). What a line becomes is in test_transcript_messages.py, the mark and the old last-100 window in
test_transcript_entries.py.

ssh is replaced by tests/fake_ssh (local `sh -c`, HOME in tmp_path). No Claude Code session is started. Every
line here is synthetic.

The contract: `transcript.read_entries(remote, session, after=None, messages=10)` -> `{"entries", "mark",
"reset", "omitted", "more"}`; `transcript.FIRST_MESSAGES = 10`. `messages` counts what the page shows as one
thing. The old limits (the last 100 messages of the old counting, ANSWER_BUDGET, MAX_WINDOW) stay above it.

Rules pinned by the test writer (not by the maintainer):
- Entries are in file order, a result after its call, parallel calls as call, call, result, result. A RUN is
  therefore: `tool` entries with nothing but `result` and `notice` entries (and hidden lines) between them.
  `user`, `assistant`, `command`, `bash` and `peer` end a run and are one unit each.
- A result comes along exactly when its call is shown, also when an ending entry lies between the two.
- `more` is True exactly when `messages=100` would give other entries than this read. Where exactly the notices
  older than the oldest shown unit go is not pinned.
"""
import json

import pytest

from fakes import FAKE_SSH_WORDS

SID = "0f8fad5b-d9cb-469f-a165-70867728950e"
CWD = "/srv/work/my.proj"
DIR = "-srv-work-my-proj"
CJK = "\u6f22"   # 3 bytes in UTF-8
BUDGET = 2 * 1024 * 1024


def tr():
    from claude_code_sessions import transcript

    return transcript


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


def append(path, lines):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("".join(line + "\n" for line in lines))


def read(after=None, **kw):
    from claude_code_sessions.remote import Remote
    from claude_code_sessions.sessions import SessionInfo

    session = SessionInfo(id="aaaa1111", session_id=SID, cwd=CWD, kind="background", name=None,
                          state=None, status=None, waiting_for=None, pid=None)
    return tr().read_entries(Remote(host="box1", ssh=FAKE_SSH_WORDS), session, after, **kw)


def line(kind, content, **extra):
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, **extra})


def user(t):
    return line("user", t)


def said(t):
    return line("assistant", [{"type": "text", "text": t}])


def call(i, **inp):
    return line("assistant", [{"type": "tool_use", "id": "c%s" % i, "name": "Bash",
                               "input": inp or {"command": "x"}}])


def done(i, content="ok"):
    return line("user", [{"type": "tool_result", "tool_use_id": "c%s" % i, "content": content}])


def calls(first, last):
    """Calls `first`..`last` (both), each followed by its result."""
    return [x for i in range(first, last + 1) for x in (call(i), done(i))]


def command():
    return user("<command-name>/context</command-name><command-args></command-args>")


def bash():
    return user("<bash-input>ls</bash-input>")


def peer():
    return line("user", '<cross-session-message from="x" from-name="pal">hi</cross-session-message>', isMeta=True)


def task_notice():
    return user("<task-notification><summary>built</summary><status>completed</status></task-notification>")


def interrupt():
    return user("[Request interrupted by user]")


def compacted():
    return json.dumps({"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted"})


def hidden():
    return [json.dumps({"type": "system", "content": "noise"}),
            line("assistant", [{"type": "thinking", "thinking": "t", "signature": "s"}])]


def shape(got):
    """The entries as short words: the text, the call id, `=<id>` for a result, else the kind."""
    out = []
    for e in got["entries"] if isinstance(got, dict) else got:
        if e["kind"] in ("user", "assistant"):
            out.append(e["text"])
        elif e["kind"] == "tool":
            out.append(e["id"])
        elif e["kind"] == "result":
            out.append("=" + e["toolUseId"])
        else:
            out.append(e["kind"])
    return out


def run_shape(first, last):
    return [x for i in range(first, last + 1) for x in ("c%d" % i, "=c%d" % i)]


def size(answer):
    return len(json.dumps(answer, ensure_ascii=False).encode("utf-8"))


# --- the default --------------------------------------------------------------------------------


def test_the_first_read_is_ten_messages():
    assert tr().FIRST_MESSAGES == 10


def test_a_first_read_without_messages_returns_the_last_10_and_says_more_and_omitted(home):
    write(home, [user("m%d" % i) for i in range(12)])

    got = read()

    assert shape(got) == ["m%d" % i for i in range(2, 12)]
    assert got["more"] is True and got["omitted"] is True and got["reset"] is False and got["mark"] == 12
    assert set(got) == {"entries", "mark", "reset", "omitted", "more"}


def test_exactly_as_many_messages_as_asked_for_leave_nothing_more(home):
    write(home, [user("m%d" % i) for i in range(10)])

    got = read()

    assert len(got["entries"]) == 10 and got["more"] is False and got["omitted"] is False


def test_an_empty_transcript_has_nothing_more(home):
    write(home, [])

    assert read(messages=1) == {"entries": [], "mark": 0, "reset": False, "omitted": False, "more": False}


# --- what counts as one -------------------------------------------------------------------------


@pytest.mark.parametrize("n, kinds", [
    (1, ["peer"]),
    (2, ["bash", "peer"]),
    (3, ["command", "bash", "peer"]),
    (4, ["assistant", "command", "bash", "peer"]),
    (5, ["user", "assistant", "command", "bash", "peer"]),
])
def test_user_and_assistant_text_command_bash_and_peer_are_one_each(home, n, kinds):
    write(home, [user("older"), user("q"), said("a"), command(), bash(), peer()])

    got = read(messages=n)

    assert [e["kind"] for e in got["entries"]] == kinds and got["more"] is True


def test_a_run_of_tool_calls_is_one_message_and_comes_with_its_results(home):
    write(home, [user("u0"), user("u1")] + calls(1, 5) + [said("a")])

    two = read(messages=2)
    three = read(messages=3)

    assert shape(two) == run_shape(1, 5) + ["a"] and two["more"] is True and two["omitted"] is True
    assert shape(three) == ["u1"] + run_shape(1, 5) + ["a"] and three["more"] is True
    assert shape(read(messages=4)) == ["u0", "u1"] + run_shape(1, 5) + ["a"]
    assert read(messages=4)["more"] is False and read(messages=4)["omitted"] is False


def test_ten_messages_reach_back_over_long_runs(home):
    lines = []
    for turn in range(8):   # per turn: a prompt, a run of 3 calls, a reply -> 3 messages
        lines += [user("q%d" % turn)] + calls(turn * 10, turn * 10 + 2) + [said("a%d" % turn)]
    write(home, lines)

    got = read()

    expected = ["a4"]   # 3 turns (9 messages) and the reply before them
    for turn in (5, 6, 7):
        expected += ["q%d" % turn] + run_shape(turn * 10, turn * 10 + 2) + ["a%d" % turn]
    assert shape(got) == expected and got["more"] is True


def test_parallel_calls_and_their_results_are_one_run(home):
    write(home, [user("q"), call(1), call(2), done(1), done(2), call(3), done(3)])

    got = read(messages=1)

    assert shape(got) == ["c1", "c2", "=c1", "=c2", "c3", "=c3"] and got["more"] is True


@pytest.mark.parametrize("between", [task_notice, interrupt, compacted], ids=["task", "interrupt", "compact"])
def test_a_notice_neither_counts_nor_ends_a_run(home, between):
    write(home, [user("q")] + calls(1, 1) + [between()] + calls(2, 2) + [said("a")])

    two = read(messages=2)

    assert shape(two) == ["c1", "=c1", "notice", "c2", "=c2", "a"] and two["more"] is True
    assert shape(read(messages=3))[0] == "q" and read(messages=3)["more"] is False


def test_a_notice_after_the_last_message_comes_along_without_counting(home):
    write(home, [user("u0"), user("u1"), task_notice()])

    got = read(messages=1)

    assert shape(got) == ["u1", "notice"] and got["more"] is True


def test_hidden_lines_do_not_end_a_run(home):
    write(home, [user("q")] + calls(1, 1) + hidden() + calls(2, 2))

    assert shape(read(messages=1)) == run_shape(1, 2)


@pytest.mark.parametrize("between", [lambda: said("x"), lambda: user("x"), command, bash, peer],
                         ids=["assistant", "user", "command", "bash", "peer"])
def test_text_command_bash_and_peer_end_a_run(home, between):
    write(home, calls(1, 1) + [between()] + calls(2, 2))

    got = read(messages=1)

    assert shape(got) == run_shape(2, 2) and got["more"] is True
    assert len(read(messages=2)["entries"]) == 3
    assert len(read(messages=3)["entries"]) == 5 and read(messages=3)["more"] is False


def test_only_the_results_of_shown_calls_come_along(home):
    write(home, [call(1), user("typed while busy"), done(1), said("a")])

    two = read(messages=2)

    assert shape(two) == ["typed while busy", "a"] and two["more"] is True
    assert shape(read(messages=3)) == ["c1", "typed while busy", "=c1", "a"]


def test_a_run_that_lies_over_several_read_windows_is_kept_whole(home):
    noise = [json.dumps({"type": "system", "content": "n"})] * 300
    lines = [user("q")]
    for i in range(30):
        lines += calls(i, i) + noise   # about 9000 lines
    write(home, lines)

    got = read(messages=1)

    assert shape(got) == run_shape(0, 29) and got["more"] is True and got["omitted"] is True


# --- more, omitted, and the old limits above ----------------------------------------------------


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6, 7, 10])
def test_more_is_true_exactly_when_the_largest_read_gives_something_else(home, n):
    write(home, [compacted(), user("u0")] + calls(1, 3) + [task_notice()] + calls(4, 4) + [said("a0"), command()]
          + calls(5, 6) + [interrupt(), user("u1"), said("a1"), task_notice()])

    got, largest = read(messages=n), read(messages=100)

    assert got["more"] is (got["entries"] != largest["entries"])
    assert got["entries"] == largest["entries"][len(largest["entries"]) - len(got["entries"]):]
    assert largest["more"] is False


def test_messages_100_is_the_last_100_of_the_old_counting_and_omitted_says_there_is_older(home):
    write(home, [user("m%d" % i) for i in range(130)])

    got = read(messages=100)

    assert shape(got) == ["m%d" % i for i in range(30, 130)]
    assert got["omitted"] is True and got["more"] is False


def test_messages_100_stops_at_the_old_cap_though_these_are_few_units(home):
    write(home, [user("u%d" % i) for i in range(50)] + calls(1, 60) + [user("v%d" % i) for i in range(20)])
    old_window = ["u%d" % i for i in range(30, 50)] + run_shape(1, 60) + ["v%d" % i for i in range(20)]

    largest = read(messages=100)   # 100 messages of the old counting, 41 units

    assert shape(largest) == old_window and largest["more"] is False and largest["omitted"] is True
    assert shape(read(messages=41)) == old_window and read(messages=41)["more"] is False
    assert shape(read(messages=40)) == old_window[1:] and read(messages=40)["more"] is True


def test_a_run_longer_than_the_old_cap_is_cut_by_the_old_cap_and_nothing_more_can_be_had(home):
    write(home, [user("q")] + calls(1, 150))

    got = read()

    assert shape(got) == run_shape(51, 150)
    assert got["omitted"] is True and got["more"] is False


def test_messages_beyond_max_window_lines_are_omitted_and_no_larger_read_brings_them(home):
    noise = [json.dumps({"type": "system", "content": "n"})] * 20000
    write(home, [user("early")] + noise + [user("late 1"), user("late 2")])

    got = read()

    assert shape(got) == ["late 1", "late 2"] and got["omitted"] is True and got["more"] is False


# --- the byte budget ----------------------------------------------------------------------------


def test_more_says_whether_a_larger_read_fits_the_budget_still_and_is_false_once_it_cut(home):
    write(home, [said("%02d" % i + CJK * 20000) for i in range(40)])   # 40 messages, 2.4 MB

    ten, forty, largest = read(), read(messages=40), read(messages=100)

    assert len(ten["entries"]) == 10 and ten["more"] is True and ten["omitted"] is True
    for cut in (forty, largest):
        assert 0 < len(cut["entries"]) < 40 and size(cut) <= BUDGET
        assert cut["more"] is False and cut["omitted"] is True


def test_a_run_that_the_budget_cuts_has_no_more_though_older_messages_exist(home):
    big = CJK * 6000
    lines = [user("u0"), user("u1")]
    for i in range(98):
        lines += [call(i, command=big), done(i, big)]
    write(home, lines)

    got = read(messages=1)

    assert got["entries"] and size(got) <= BUDGET
    assert got["more"] is False and got["omitted"] is True


# --- the mark, reading on, resets ---------------------------------------------------------------


def test_the_mark_is_the_same_whatever_messages_is_and_reading_on_from_it_works(home):
    path = write(home, [user("m%d" % i) for i in range(150)])
    marks = {read(messages=n)["mark"] for n in (1, 10, 30, 100)}
    append(path, [said("new")])

    got = read(150, messages=30)

    assert marks == {150}
    assert shape(got) == ["new"] and got["mark"] == 151 and got["reset"] is False


@pytest.mark.parametrize("asked", [{}, {"messages": 1}, {"messages": 100}], ids=["default", "1", "100"])
def test_a_read_from_the_mark_appends_everything_whatever_messages_is(home, asked):
    path = write(home, [user("q")])
    mark = read()["mark"]
    append(path, [user("m%d" % i) for i in range(30)])

    got = read(mark, **asked)

    assert shape(got) == ["m%d" % i for i in range(30)]
    assert got["reset"] is False and got["omitted"] is False and got["more"] is False


@pytest.mark.parametrize("asked, n", [({}, 10), ({"messages": 3}, 3), ({"messages": 30}, 30)])
def test_a_mark_past_the_end_is_a_reset_with_that_many_messages(home, asked, n):
    write(home, [user("m%d" % i) for i in range(40)])

    got = read(500, **asked)

    assert shape(got) == ["m%d" % i for i in range(40 - n, 40)]
    assert got["reset"] is True and got["more"] is True and got["omitted"] is True and got["mark"] == 40


def test_a_reset_for_too_many_new_messages_returns_that_many(home):
    path = write(home, [user("q")])
    mark = read()["mark"]
    append(path, [user("m%d" % i) for i in range(150)])

    got = read(mark, messages=3)

    assert shape(got) == ["m147", "m148", "m149"]
    assert got["reset"] is True and got["more"] is True and got["omitted"] is True and got["mark"] == 151


def test_a_reset_over_a_long_new_run_keeps_the_run_up_to_the_old_cap(home):
    path = write(home, [user("q")])
    mark = read()["mark"]
    append(path, calls(1, 101))

    got = read(mark, messages=1)

    assert shape(got) == run_shape(2, 101)
    assert got["reset"] is True and got["more"] is False and got["omitted"] is True


def test_a_reset_for_too_many_new_lines_returns_that_many(home):
    path = write(home, [user("q")])
    mark = read()["mark"]
    append(path, [json.dumps({"type": "system", "content": "n"})] * 17000 + [user("late 1"), user("late 2")])

    got = read(mark, messages=1)

    assert shape(got) == ["late 2"] and got["reset"] is True and got["more"] is True


def test_a_reset_for_the_byte_budget_returns_that_many(home):
    path = write(home, [user("q")])
    mark = read()["mark"]
    append(path, [said("%02d" % i + CJK * 20000) for i in range(60)])   # 3.6 MB

    got = read(mark, messages=3)

    assert [e["text"][:2] for e in got["entries"]] == ["57", "58", "59"]
    assert got["reset"] is True and got["more"] is True and got["omitted"] is True and got["mark"] == 61

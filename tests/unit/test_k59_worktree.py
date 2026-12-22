"""k59: a session that works in a worktree Claude Code made for an entry belongs to that entry.

Such a session's cwd is `<entry path>/.claude/worktrees/<name>`, or a folder below it. Matching
is a comparison of paths only (no ssh). Where another entry is that worktree folder itself, the
more specific entry has the session, alone.

The transcript cannot always be placed from the cwd: a listing can keep the start folder as cwd while
the file lies under a worktree's project folder, and the other way round (seen with real Claude Code).
`result` and the page's read take the file in the cwd's project folder when it is there; otherwise the
host looks the checked session UUID up in all project folders (regular files, no symlinks) and takes
the newest, in the same one call. Preferring the cwd's file over a newer one elsewhere rests on a count
on the development machine: no UUID had a transcript in more than one project folder.

No Claude session; the tools run over test_tools' fakes, the transcript over tests/fake_ssh.
"""
import json
import os
from dataclasses import replace

import pytest

import test_tools
from claude_code_sessions import remote, sessions, transcript
from claude_code_sessions.registry import Entry
from claude_code_sessions.remote import Remote
from claude_code_sessions.sessions import SessionInfo
from fakes import FAKE_SSH_WINDOWS_WORDS, posix_only
from test_tools import ASKED, REGISTRY, S_A, S_OUT, env  # noqa: F401
from test_transcript import SID, assistant, home, info, make_remote, text, write_transcript  # noqa: F401

ALPHA = "/srv/dev/alpha"
TREE = ALPHA + "/.claude/worktrees/fix-1"
S_TREE = replace(S_A, cwd=TREE)


def entry(path):
    return Entry(name="alpha", host="box1", path=path, description="d")


def found(path, cwd, home_=None):
    return bool(sessions.sessions_for(entry(path), [SessionInfo(id="3f9a1c20", cwd=cwd)], home_))


# --- the matching ---------------------------------------------------------------------------------


@pytest.mark.parametrize("path, cwd, home_", [
    (ALPHA, TREE, None),
    (ALPHA, TREE + "/", None),
    (ALPHA, TREE + "/src/deep", None),
    (ALPHA + "/", TREE, None),
    ("~/dev/alpha", "/home/tester/dev/alpha/.claude/worktrees/w", "/home/tester"),
    ("~", "/home/tester/.claude/worktrees/w", "/home/tester"),
    ("C:/Users/jo/proj", r"C:\Users\jo\proj\.claude\worktrees\w1", None),
    ("C:/Users/jo/proj", r"c:\users\JO\Proj\.Claude\Worktrees\w1\src", None),
    ("~/proj", r"C:\Users\jo\proj\.claude\worktrees\w1", "C:/Users/jo"),
], ids=["worktree", "trailing_slash", "below", "entry_with_slash", "tilde", "home_entry", "windows",
        "windows_case", "windows_tilde"])
def test_a_worktree_of_the_entry_folder_belongs_to_it(path, cwd, home_):
    assert found(path, cwd, home_)


@pytest.mark.parametrize("path, cwd, home_", [
    (ALPHA, ALPHA + "-other", None),
    (ALPHA, ALPHA + "-other/.claude/worktrees/w", None),
    (ALPHA, ALPHA + "/.claude", None),
    (ALPHA, ALPHA + "/.claude/worktrees", None),
    (ALPHA, ALPHA + "/.claude/worktrees/", None),
    (ALPHA, ALPHA + "/.claude/worktrees-old/w", None),
    (ALPHA, ALPHA + "/src", None),
    (ALPHA, ALPHA + "/src/.claude/worktrees/w", None),
    (ALPHA, "/srv/dev/Alpha/.claude/worktrees/w", None),
    (ALPHA, ALPHA + "/.Claude/Worktrees/w", None),
    ("~/dev/alpha", "/home/tester/dev/alpha/.claude/worktrees/w", None),
    ("C:/Users/jo/proj", r"C:\Users\jo\proj-other\.claude\worktrees\w", None),
    ("C:/Users/jo/proj", r"C:\Users\jo\proj\.claude\worktrees", None),
    ("C:/Users/jo/proj", r"C:\Users\jo\proj\src", None),
], ids=["sibling", "siblings_worktree", "dot_claude", "worktrees", "worktrees_slash", "other_folder",
        "subfolder", "subfolders_worktree", "posix_case", "posix_case_inside", "tilde_without_home",
        "windows_sibling", "windows_worktrees", "windows_subfolder"])
def test_only_a_worktree_of_the_entry_folder_belongs_to_it(path, cwd, home_):
    """Guard."""
    assert not found(path, cwd, home_)


# --- through the tools ----------------------------------------------------------------------------


def listed(env, **args):
    out = env.call("claude_sessions", action="list", host="box1", **args)
    [row] = out["hosts"]
    return {s["id"]: s["entry"] for s in row["sessions"]}


def test_list_shows_a_worktree_session_under_its_entry(env):
    env.sessions["box1"] = [S_TREE, replace(S_OUT, cwd=ALPHA + "-other/.claude/worktrees/w")]
    assert listed(env) == {S_A.id: "alpha", S_OUT.id: None}
    assert listed(env, entry="alpha") == {S_A.id: "alpha"}


@pytest.mark.parametrize("session", [None, S_A.id], ids=["by_entry", "with_session"])
def test_send_by_entry_reaches_a_worktree_session(env, session):
    env.sessions["box1"] = [S_TREE]
    named = {"session": session} if session else {}
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **named, **ASKED)
    assert out["status"] in ("sent", "replied", "not_sent"), out
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert args[1] == S_A.name


@pytest.mark.parametrize("place", [{"entry": "alpha"}, {"host": "box1", "path": ALPHA}],
                         ids=["entry", "host_path"])
def test_result_stop_and_remove_reach_a_worktree_session(env, place):
    env.sessions["box1"] = [S_TREE]
    out = env.call("claude_sessions", action="result", **place)
    assert out["status"] == "ok" and out["id"] == S_A.id, out
    out = env.call("claude_sessions", action="stop", session=S_A.id, confirm=True, **place)
    assert out["status"] == "ok", out
    out = env.call("claude_sessions", action="remove", confirm=True, **place)
    assert out["status"] == "ok", out
    assert [a[1] for a, _k in env.calls("sessions.stop") + env.calls("sessions.remove")] == [S_A.id] * 2


def test_send_without_session_is_ambiguous_with_one_in_the_folder_and_one_in_a_worktree(env):
    env.sessions["box1"] = [S_A, replace(S_OUT, cwd=TREE)]
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert out["status"] == "ambiguous", out
    assert sorted(s["id"] for s in out["sessions"]) == sorted([S_A.id, S_OUT.id])
    assert env.calls("messenger.start_delivery") == []


def test_follow_reports_a_worktree_session_under_its_entry(env):
    env.sessions["box1"] = [S_TREE]
    out = env.call("claude_sessions", action="follow", host="box1", session=S_A.id)
    assert out["status"] == "ok", out
    assert env.hermes.state.get("watch_sessions")["box1"][S_A.id]["entry"]["name"] == "alpha"


def test_a_tilde_entry_has_its_worktree_session(env):
    env.path.write_text(REGISTRY.replace("path: /srv/dev/alpha", "path: ~/dev/alpha"), encoding="utf-8")
    env.sessions["box1"] = [replace(S_A, cwd=env.host_home + "/dev/alpha/.claude/worktrees/w")]
    assert listed(env) == {S_A.id: "alpha"}
    out = env.call("claude_sessions", action="result", entry="alpha")
    assert out["status"] == "ok" and out["id"] == S_A.id, out


def test_send_without_session_leaves_another_conversations_worktree_session_alone(env):
    """The k75 rule holds for a session that works in a worktree."""
    test_tools.started_for(env, test_tools.OTHER_CONVERSATION)
    env.sessions["box1"] = [S_TREE]
    out = test_tools.send_alpha(env)
    assert out["status"] == "ambiguous" and [s["cwd"] for s in out["sessions"]] == [TREE], out
    assert env.calls("messenger.start_delivery") == []
    test_tools.send_alpha(env, session=S_A.id)
    assert len(env.calls("messenger.start_delivery")) == 1


@pytest.mark.parametrize("action", ["stop", "remove"])
def test_the_confirmation_names_the_worktree(env, action):
    env.sessions["box1"] = [S_TREE]
    out = env.call("claude_sessions", action=action, entry="alpha")
    assert out["status"] == "confirm_needed" and out["cwd"] == TREE and TREE in out["description"], out


def test_a_tilde_worktree_entry_is_more_specific_than_an_absolute_one(env):
    env.path.write_text(REGISTRY.replace(
        "settings:\n", "  tree:\n    host: box1\n    path: ~/dev/x/.claude/worktrees/w\n    description: d\n"
        "settings:\n").replace("path: /srv/dev/alpha", "path: %s/dev/x" % env.host_home), encoding="utf-8")
    env.sessions["box1"] = [replace(S_A, cwd=env.host_home + "/dev/x/.claude/worktrees/w")]
    assert env.call("claude_sessions", action="result", entry="alpha")["status"] == "no_session"
    assert env.call("claude_sessions", action="result", entry="tree")["status"] == "ok"


# --- an entry that is such a worktree itself ------------------------------------------------------


@pytest.fixture
def nested(env):
    """`alpha`, and after it in the file the entry `tree` whose folder is a worktree of alpha."""
    env.path.write_text(REGISTRY.replace(
        "settings:\n", "  tree:\n    host: box1\n    path: %s\n    description: d\nsettings:\n" % TREE),
        encoding="utf-8")
    env.sessions["box1"] = [S_TREE]
    return env


def test_the_more_specific_entry_is_shown_alone(nested):
    assert listed(nested) == {S_A.id: "tree"}
    assert listed(nested, entry="tree") == {S_A.id: "tree"}
    out = nested.call("claude_sessions", action="list", entry="alpha")
    assert [s for row in out["hosts"] for s in row["sessions"]] == [], out


def test_the_less_specific_entry_does_not_reach_the_more_specific_ones_session(nested):
    out = nested.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert out["status"] == "no_session", out
    assert nested.calls("messenger.start_delivery") == []
    out = nested.call("claude_sessions", action="send", entry="tree", message="Stand?", **ASKED)
    assert len(nested.calls("messenger.start_delivery")) == 1, out


def test_follow_takes_the_more_specific_entry(nested):
    nested.call("claude_sessions", action="follow", host="box1", session=S_A.id)
    assert nested.hermes.state.get("watch_sessions")["box1"][S_A.id]["entry"]["name"] == "tree"


# --- the transcript -------------------------------------------------------------------------------

START = "/srv/work/my.proj"                          # test_transcript's CWD and DIR
START_DIR = "-srv-work-my-proj"
MOVED = START + "/.claude/worktrees/fix-1"
MOVED_DIR = "-srv-work-my-proj--claude-worktrees-fix-1"
OTHER_DIR = "-srv-elsewhere-unrelated"
WIN_START = r"C:\Users\jo\proj"
WIN_START_DIR = "C--Users-jo-proj"
QUESTION = json.dumps({"type": "user", "message": {"role": "user", "content": "Frage"}})


def put(home, folder, says="aus der Arbeit", mtime=None):
    """A transcript of SID in the project folder `folder`, whose one reply is `says`."""
    write_transcript(home, [QUESTION, assistant(text(says))], cwd_dir=folder)
    path = home / ".claude/projects" / folder / (SID + ".jsonl")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture(params=["posix", "windows"])
def host(request, home, monkeypatch):
    """A posix host, or a Windows one as the fake has it (cmd.exe as ssh shell, the call through Git-Bash)."""
    if request.param == "posix":
        return make_remote()
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    return Remote(host="win1", ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash="/bin/bash")


@pytest.fixture
def calls(monkeypatch):
    """Every call to a host, as it is made."""
    made, real = [], remote.run

    def run(*args, **kwargs):
        made.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(remote, "run", run)
    return made


def replies(read, on, session):
    """The assistant texts `result` ("result") or the page's read ("page") gets."""
    if read == "result":
        return transcript.read_result(on, session)
    return [e["text"] for e in transcript.read_entries(on, session)["entries"] if e["kind"] == "assistant"]


READS = pytest.mark.parametrize("read", ["result", "page"])
# The page's answer for a session without a transcript (k153); `result` raises instead.
MISSING = {"entries": [], "mark": 0, "reset": False, "omitted": False, "more": False, "missing": True}


@READS
@pytest.mark.parametrize("folder", [MOVED_DIR, OTHER_DIR], ids=["worktrees_folder", "unrelated_folder"])
def test_a_transcript_elsewhere_is_found_by_the_session_uuid_in_one_call(home, host, calls, read, folder):
    put(home, folder)
    assert replies(read, host, info(cwd=START)) == ["aus der Arbeit"]
    assert len(calls) == 1, calls


@READS
@pytest.mark.parametrize("cwd", [MOVED, MOVED + "/src"], ids=["worktree", "below"])
def test_the_transcript_left_in_the_start_folder_is_found(home, host, calls, read, cwd):
    """Guard for the worktree itself."""
    put(home, START_DIR)
    assert replies(read, host, info(cwd=cwd)) == ["aus der Arbeit"]
    assert len(calls) == 1, calls


@READS
@pytest.mark.parametrize("cwd, folder", [
    (WIN_START + r"\.claude\worktrees\w1", WIN_START_DIR),
    (WIN_START, WIN_START_DIR + "--claude-worktrees-w1"),
    (WIN_START, WIN_START_DIR),
], ids=["left_in_the_start_folder", "in_the_worktrees_folder", "in_its_own_folder"])
def test_a_windows_drive_cwd_reads_its_transcript(home, monkeypatch, calls, read, cwd, folder):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    put(home, folder)
    on = Remote(host="win1", ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash="/bin/bash")
    assert replies(read, on, info(cwd=cwd)) == ["aus der Arbeit"]
    assert len(calls) == 1, calls


@READS
@pytest.mark.parametrize("newest", [MOVED_DIR, OTHER_DIR])
def test_of_several_transcripts_elsewhere_the_newest_is_read(home, host, calls, read, newest):
    for folder in (MOVED_DIR, OTHER_DIR):
        put(home, folder, says=folder, mtime=2000 if folder == newest else 1000)
    assert replies(read, host, info(cwd=START)) == [newest]
    assert len(calls) == 1, calls


@READS
def test_the_transcript_in_the_cwds_folder_goes_before_a_newer_one_elsewhere(home, host, read):
    """Guard."""
    put(home, START_DIR, says="hier", mtime=1000)
    put(home, OTHER_DIR, says="dort", mtime=2000)
    assert replies(read, host, info(cwd=START)) == ["hier"]


@READS
def test_a_project_folder_with_a_space_in_its_name_is_searched(home, host, read):
    put(home, "a folder")
    assert replies(read, host, info(cwd=START)) == ["aus der Arbeit"]


@posix_only("a symlink needs a privilege on Windows")
@READS
def test_a_newer_directory_or_symlink_of_that_name_is_passed_over(home, host, read):
    put(home, OTHER_DIR, says="die echte", mtime=1000)
    outside = home / "outside.jsonl"
    outside.write_text(assistant(text("hinter dem Link")) + "\n", encoding="utf-8")
    os.utime(outside, (3000, 3000))
    (home / ".claude/projects/-link").mkdir()
    (home / ".claude/projects/-link" / (SID + ".jsonl")).symlink_to(outside)
    (home / ".claude/projects/-dir" / (SID + ".jsonl")).mkdir(parents=True)
    assert replies(read, host, info(cwd=START)) == ["die echte"]


@posix_only("a symlink needs a privilege on Windows")
@READS
@pytest.mark.parametrize("what", ["directory", "symlink"])
def test_a_directory_or_symlink_alone_is_no_transcript(home, host, read, what):
    """Guard."""
    path = home / ".claude/projects" / OTHER_DIR / (SID + ".jsonl")
    if what == "directory":
        path.mkdir(parents=True)
    else:
        outside = home / "outside.jsonl"
        outside.write_text(assistant(text("hinter dem Link")) + "\n", encoding="utf-8")
        path.parent.mkdir(parents=True)
        path.symlink_to(outside)
    if read == "page" and what == "directory":  # no file of that name: nothing there yet (k153)
        assert transcript.read_entries(host, info(cwd=START)) == MISSING
    else:
        with pytest.raises(transcript.TranscriptError):
            replies(read, host, info(cwd=START))


@READS
def test_without_a_transcript_result_names_the_derived_path_and_the_page_says_missing(home, host, calls, read):
    """Guard: another session's transcript is not taken."""
    write_transcript(home, [QUESTION], sid="11111111-2222-4333-8444-555555555555", cwd_dir=OTHER_DIR)
    if read == "page":
        assert transcript.read_entries(host, info(cwd=START)) == MISSING
    else:
        with pytest.raises(transcript.TranscriptError, match="%s/%s.jsonl" % (START_DIR, SID)):
            replies(read, host, info(cwd=START))
    assert len(calls) == 1, calls


@READS
@pytest.mark.parametrize("sid", ["*", "../../x", SID[:-1] + "?", SID + " x", "$(id)", "", None])
def test_an_invalid_session_uuid_never_reaches_the_host(home, calls, read, sid):
    """Guard: the UUID is what the host would search for."""
    if read == "page" and sid is None:  # listed without a UUID: nothing to read yet (k153)
        assert transcript.read_entries(make_remote(), info(cwd=START, session_id=sid)) == MISSING
    else:
        with pytest.raises(ValueError):
            replies(read, make_remote(), info(cwd=START, session_id=sid))
    assert calls == []

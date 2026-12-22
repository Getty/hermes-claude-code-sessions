"""A session without a transcript is not an error (card k153). A session that waits for trust or an MCP
server before its first message has no transcript file yet; that must be told apart from a transcript that
cannot be read.

The real read script runs: ssh is tests/fake_ssh, which runs it locally with HOME in tmp_path. No Claude
Code session is started. Not exercised on Windows.

Decisions of the test writer (not of the maintainer):
- "A projects folder on the way cannot be searched" covers `.claude`, `.claude/projects`, the cwd's own
  folder, another project folder that holds the file, and a `projects` folder that can be entered but not
  listed (the file in another folder could not be looked for).
- A failing ssh raises what it raises today (`remote.RemoteError`), which the route answers with 502.
"""
import asyncio
import os
import sys
from types import SimpleNamespace

import pytest

from fakes import FAKE_SSH_WORDS, posix_only

HOST = "box1"
SID = "0f8fad5b-d9cb-469f-a165-70867728950e"
OTHER_SID = "a4c85f07-d319-4b6e-8120-3fe7b9d6c452"
CWD = "/srv/work/my.proj"
DIR = "-srv-work-my-proj"
OTHER_DIR = "-srv-work-my-proj--claude-worktrees-x"
MISSING = {"entries": [], "mark": 0, "reset": False, "omitted": False, "more": False, "missing": True}
LINE = '{"type": "user", "message": {"role": "user", "content": "hello"}}\n'

needs_permissions = [
    posix_only("chmod does not take rights away on Windows"),
    pytest.mark.skipif(sys.platform != "win32" and os.geteuid() == 0, reason="root reads and searches anything"),
]


def permissions(test):
    for mark in needs_permissions:
        test = mark(test)
    return test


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


def read(after=None, **kw):
    return tr().read_entries(make_remote(), info(**kw), after)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    return h


@pytest.fixture
def chmod():
    """`chmod(path, mode)`, undone after the test so tmp_path can be removed."""
    changed = []

    def change(path, mode):
        changed.append((path, path.stat().st_mode))
        path.chmod(mode)

    yield change
    for path, mode in reversed(changed):
        path.chmod(mode)


def folder(home, name=DIR):
    d = home / ".claude" / "projects" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def write(home, name=DIR, sid=SID, text=LINE):
    path = folder(home, name) / (sid + ".jsonl")
    path.write_text(text, encoding="utf-8")
    return path


# What the host holds when the session has no transcript yet.
NO_FILE = {
    "no .claude at all": lambda home: None,
    "no project folder of the cwd": lambda home: folder(home, "-srv-elsewhere"),
    "an empty project folder": lambda home: folder(home),
    "only other sessions' transcripts": lambda home: (write(home, sid=OTHER_SID),
                                                      write(home, name=OTHER_DIR, sid=OTHER_SID)),
}


@pytest.mark.parametrize("after", [None, 0])
@pytest.mark.parametrize("layout", list(NO_FILE))
def test_no_transcript_file_is_a_missing_answer_not_an_error(home, layout, after):
    NO_FILE[layout](home)

    assert read(after) == MISSING


@pytest.mark.parametrize("after", [None, 0])
def test_a_file_in_another_project_folder_is_read_and_is_not_missing(home, after):
    write(home, name=OTHER_DIR)

    got = read(after)

    assert [e["text"] for e in got["entries"]] == ["hello"] and got["mark"] == 1
    assert "missing" not in got


@pytest.mark.parametrize("after", [None, 0])
def test_an_empty_transcript_file_is_there_and_not_missing(home, after):
    write(home, text="")

    got = read(after)

    assert got["entries"] == [] and got["mark"] == 0 and "missing" not in got


@pytest.mark.parametrize("after", [None, 0])
def test_a_session_without_a_session_id_is_missing_and_the_host_is_not_asked(home, tmp_path, monkeypatch, after):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))

    assert read(after, session_id=None) == MISSING
    assert not log.exists(), log.read_text()


@pytest.mark.parametrize("sid", ["", "nonsense", "../../etc/passwd", 7])
def test_a_malformed_session_id_stays_a_value_error(home, sid):
    with pytest.raises(ValueError):
        read(session_id=sid)


def test_a_file_that_is_gone_after_messages_were_read_is_an_error(home):
    path = write(home)
    mark = read()["mark"]
    path.unlink()

    with pytest.raises(tr().TranscriptError):
        read(mark)


@permissions
@pytest.mark.parametrize("after", [None, 0])
@pytest.mark.parametrize("name", [DIR, OTHER_DIR], ids=["in the cwd's folder", "in another folder"])
def test_an_unreadable_file_is_an_error(home, chmod, name, after):
    chmod(write(home, name=name), 0)

    with pytest.raises(tr().TranscriptError):
        read(after)


# (where the file is, which folder is closed, to which mode[, the project folder OTHER_DIR as a link to this])
CLOSED = {
    "the cwd's project folder, file inside": (DIR, ".claude/projects/" + DIR, 0),
    "the cwd's project folder, nothing inside": (None, ".claude/projects/" + DIR, 0),
    "another project folder that holds the file": (OTHER_DIR, ".claude/projects/" + OTHER_DIR, 0),
    "the projects folder": (DIR, ".claude/projects", 0),
    ".claude": (DIR, ".claude", 0),
    "a projects folder that cannot be listed": (OTHER_DIR, ".claude/projects", 0o100),
    "a project folder that is a dangling link": (None, None, 0, "gone"),
    "a project folder that is a link behind a closed folder": (None, "store", 0, "store/kept"),
}


@permissions
@pytest.mark.parametrize("after", [None, 0])
@pytest.mark.parametrize("case", list(CLOSED))
def test_a_folder_that_cannot_be_searched_is_an_error_not_a_missing_transcript(home, chmod, case, after):
    where, closed, mode, *link = CLOSED[case]
    folder(home)
    if where:
        write(home, name=where)
    if link:
        target = home / link[0]
        if closed:  # the transcript lies behind the closed folder
            target.mkdir(parents=True)
            (target / (SID + ".jsonl")).write_text(LINE, encoding="utf-8")
        (home / ".claude" / "projects" / OTHER_DIR).symlink_to(target)
    if closed:
        chmod(home / closed, mode)

    with pytest.raises(tr().TranscriptError):
        read(after)


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("after", [None, 0])
@pytest.mark.parametrize("link", [".claude", ".claude/projects"])
def test_a_dangling_claude_or_projects_link_is_an_error(home, link, after):
    (home / link).parent.mkdir(exist_ok=True)
    (home / link).symlink_to(home / "gone")

    with pytest.raises(tr().TranscriptError):
        read(after)


def test_a_session_without_a_session_id_after_messages_were_read_raises(home):
    with pytest.raises((ValueError, tr().TranscriptError)):
        read(5, session_id=None)


@pytest.mark.parametrize("after", [None, 0])
def test_a_failing_ssh_is_an_error_not_a_missing_transcript(home, monkeypatch, after):
    from claude_code_sessions.remote import RemoteError

    monkeypatch.setenv("FAKE_SSH_MODE", "refused")

    with pytest.raises((RemoteError, tr().TranscriptError)):
        read(after)


def test_the_result_of_a_session_without_a_transcript_stays_an_error(home):
    with pytest.raises(tr().TranscriptError):
        tr().read_result(make_remote(), info())


# --- GET /transcript ---------------------------------------------------------------------------


@pytest.fixture
def get(home, monkeypatch):
    """The real route and the real read over fake ssh; only the listing of the session is played."""
    pytest.importorskip("fastapi")
    httpx = pytest.importorskip("httpx")
    from fastapi import FastAPI

    from claude_code_sessions.dashboard import plugin_api

    def call(after=None, **session):
        found = SimpleNamespace(deps=SimpleNamespace(remote=lambda host: make_remote()))
        monkeypatch.setattr(plugin_api, "_listed", lambda host, wanted: (found, None, info(**session)))
        app = FastAPI()
        app.include_router(plugin_api.router)
        params = {"host": HOST, "session": "aaaa1111"}
        if after is not None:
            params["after"] = str(after)

        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                return await client.get("/transcript", params=params)

        return asyncio.run(run())

    return call


@pytest.mark.parametrize("session", [{}, {"session_id": None}], ids=["no file", "no session id"])
def test_the_route_passes_missing_through_with_status_200(get, session):
    got = get(**session)

    assert got.status_code == 200, got.text
    assert got.json() == {"status": "ok", "host": HOST, "session": "aaaa1111", **MISSING}


def test_the_route_answers_502_for_a_file_that_is_gone(get):
    got = get(after=5)

    assert got.status_code == 502, got.text


@permissions
def test_the_route_answers_502_for_a_folder_that_cannot_be_searched(home, chmod, get):
    write(home)
    chmod(folder(home), 0)

    got = get()

    assert got.status_code == 502, got.text

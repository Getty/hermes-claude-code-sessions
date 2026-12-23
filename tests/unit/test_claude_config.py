"""Trust and project-MCP answers on the host (card k68): `claude_code_sessions/claude_config.py`.

Two layers. The pure functions (`parse_pending_mcp`, `trusted_in`, `with_trust`, `merge_mcp_choice`)
are called directly. The functions that touch the host go through tests/fake_ssh (ssh replaced by
a local `sh -c`) with HOME in tmp_path, so the host side scripts really run: lock directory, read,
temp file, rename. `claude` is a fake that prints a recorded `claude mcp list`; no real Claude Code
runs and the maintainer's `~/.claude.json` is never touched.

Failures are injected by wrapping `remote.run` (and `claude_config.run`, whichever the module
calls): the wrapper recognises the call that carries the file content to write by a sentinel value
in the config, and fails it or swallows it. That way the tests do not depend on how many scripts
the module uses.

Decisions of the test writer (not of the maintainer): the error type of `trust_folder` and
`record_mcp_choice` is not fixed by the card; the tests accept any exception except the ones that
mean a typo (AttributeError, TypeError, NameError). `pending_mcp_servers` raises
`sessions.SessionError` (the card says so).
"""
import json
import os
import re
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest

from fakes import bash_path, posix_pwd, FAKE_SSH_WORDS, msys_path, posix_only, profile_path_line, write_lf, write_script

HERE = Path(__file__).resolve().parent
HOST = "box1"
SENTINEL = "k68-write-me-4711"

# `claude mcp list` of Claude Code 2.1.339 (survey of k68): a header, servers that run, and the
# project servers waiting for approval.
MCP_LIST = """\
Checking MCP server health…

plugin:demo:files: /usr/bin/demo-files - ✓ Connected
user-search: https://search.example.invalid/mcp (HTTP) - ✗ Failed to connect
k68dummy: /bin/true - ⏸ Pending approval (run `claude` to approve)
web.docs: https://docs.example.invalid/mcp (HTTP) - ⏸ Pending approval (run `claude` to approve)
db-tool: npx -y @example/db-tool --flag - ⏸ Pending approval (run `claude` to approve)
"""
PENDING_NAMES = ["k68dummy", "web.docs", "db-tool"]

FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\\n")
if os.environ.get("FAKE_CLAUDE_MODE") == "broken":
    sys.stderr.write("Error: something broke\\n")
    sys.exit(1)
sys.stdout.write(open(os.environ["FAKE_CLAUDE_MCP_LIST"], encoding="utf-8").read())
"""


def cfg():
    from claude_code_sessions import claude_config

    return claude_config


def remote_mod():
    from claude_code_sessions import remote

    return remote


def sessions_mod():
    from claude_code_sessions import sessions

    return sessions


@pytest.fixture
def host(tmp_path, monkeypatch):
    """HOME of the 'host' in tmp_path, with a fake `claude` first on the login shell's PATH."""
    home = tmp_path / "home"
    bindir = tmp_path / "bin"
    work = home / "dev" / "proj"
    for d in (home, bindir, work):
        d.mkdir(parents=True)
    claude = bindir / "claude"
    write_script(claude, FAKE_CLAUDE)
    write_lf(home / ".bash_profile", profile_path_line(bindir))
    (tmp_path / "mcp-list.txt").write_text(MCP_LIST, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "claude.log"))
    monkeypatch.setenv("FAKE_CLAUDE_MCP_LIST", str(tmp_path / "mcp-list.txt"))
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_CLAUDE_MODE", raising=False)
    return home


def make_remote():
    return remote_mod().Remote(host=HOST, ssh=FAKE_SSH_WORDS)


def config_file(home):
    return home / ".claude.json"


def lock_dir(home):
    return home / ".claude.json.lock"


def leftovers(folder):
    """Files a half-done write would leave next to `.claude.json` (temp files)."""
    return sorted(p.name for p in folder.iterdir() if p.name.startswith(".claude.json") and p.name != ".claude.json"
                  and p.name != ".claude.json.lock")


def write_config(home, data, mode=0o600):
    f = config_file(home)
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    f.chmod(mode)
    return f


def inject(monkeypatch, *, fail=None, swallow=None):
    """Wrap remote.run: a call whose argv or stdin contains SENTINEL fails (rc 1) or is swallowed
    (rc 0, nothing run)."""
    rm = remote_mod()
    real = rm.run

    def wrapper(remote, argv, **kw):
        text = " ".join(argv) + "\n" + (kw.get("stdin") or "")
        if SENTINEL in text:
            if fail:
                return rm.Completed(1, "", fail)
            if swallow:
                return rm.Completed(0, "", "")
        return real(remote, argv, **kw)

    monkeypatch.setattr(rm, "run", wrapper)
    monkeypatch.setattr(cfg(), "run", wrapper, raising=False)


def raises_real_error():
    """pytest.raises(Exception) that does not accept a typo as the expected error."""
    class Ctx:
        def __enter__(self):
            self.inner = pytest.raises(Exception)
            self.info = self.inner.__enter__()
            return self.info

        def __exit__(self, *exc):
            result = self.inner.__exit__(*exc)
            assert not isinstance(self.info.value, (AttributeError, TypeError, NameError)), repr(self.info.value)
            return result
    return Ctx()


# ---- parse_pending_mcp -----------------------------------------------------------------------

def test_parse_pending_mcp_takes_only_the_pending_names():
    assert cfg().parse_pending_mcp(MCP_LIST) == PENDING_NAMES


@pytest.mark.parametrize("text", [
    "",
    "Checking MCP server health…\n",
    "No MCP servers configured.\n",
    "user-search: https://search.example.invalid/mcp (HTTP) - ✓ Connected\n"
    "plugin:demo:files: /usr/bin/demo-files - ✗ Failed to connect\n",
])
def test_parse_pending_mcp_without_pending_lines_is_empty(text):
    assert cfg().parse_pending_mcp(text) == []


def test_parse_pending_mcp_ignores_a_connected_line_that_mentions_pending():
    text = "odd: /bin/true --note=Pending approval - ✓ Connected\n"
    assert cfg().parse_pending_mcp(text) == []


def test_parse_pending_mcp_passes_no_other_line_on():
    """The other lines carry personal paths; only names come out."""
    out = cfg().parse_pending_mcp(MCP_LIST)
    assert all(isinstance(n, str) and "/" not in n and " " not in n for n in out), out


# ---- trusted_in ------------------------------------------------------------------------------

def trusted(**projects):
    return {"projects": {k: {"hasTrustDialogAccepted": v} for k, v in projects.items()}}


@pytest.mark.parametrize("config, path, expected", [
    ({"projects": {"/srv/dev/alpha": {"hasTrustDialogAccepted": True}}}, "/srv/dev/alpha", True),
    ({"projects": {"/srv/dev": {"hasTrustDialogAccepted": True}}}, "/srv/dev/alpha", True),
    ({"projects": {"/srv/dev": {"hasTrustDialogAccepted": True}}}, "/srv/dev/alpha/deep/er", True),
    ({"projects": {"/srv/dev/alpha/": {"hasTrustDialogAccepted": True}}}, "/srv/dev/alpha", True),
    ({"projects": {"/srv/dev/alpha": {"hasTrustDialogAccepted": True}}}, "/srv/dev/alpha/", True),
    ({"projects": {"/srv/dev/alpha": {"hasTrustDialogAccepted": False}}}, "/srv/dev/alpha", False),
    ({"projects": {"/srv/dev/alpha": {"hasTrustDialogAccepted": "true"}}}, "/srv/dev/alpha", False),
    ({"projects": {"/srv/dev/alpha": {"hasCompletedProjectOnboarding": True}}}, "/srv/dev/alpha", False),
    ({"projects": {"/srv/dev/alphabet": {"hasTrustDialogAccepted": True}}}, "/srv/dev/alpha", False),
    ({"projects": {"/srv/dev/alpha/sub": {"hasTrustDialogAccepted": True}}}, "/srv/dev/alpha", False),
    ({"projects": {}}, "/srv/dev/alpha", False),
    ({"numStartups": 3}, "/srv/dev/alpha", False),
    ({}, "/srv/dev/alpha", False),
], ids=["exact", "ancestor", "deep_ancestor", "key_slash", "path_slash", "false", "string_true", "other_key",
        "prefix_sibling", "child_only", "no_projects", "no_projects_key", "empty"])
def test_trusted_in(config, path, expected):
    assert cfg().trusted_in(config, path) is expected


def test_trusted_in_an_explicit_false_below_a_trusted_ancestor_is_trusted():
    """The card: projects[path] or an ancestor with true counts."""
    config = trusted(**{"/srv/dev": True, "/srv/dev/alpha": False})
    assert cfg().trusted_in(config, "/srv/dev/alpha") is True


# ---- with_trust ------------------------------------------------------------------------------

BIG = {
    "numStartups": 41,
    "installMethod": "native",
    "oauthAccount": {"emailAddress": "someone@example.invalid"},
    "mcpServers": {"x": {"command": "x"}},
    "projects": {
        "/srv/dev/other": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"], "lastCost": 1.5},
        "/srv/dev/alpha": {"allowedTools": [], "hasCompletedProjectOnboarding": True,
                           "hasTrustDialogAccepted": False, "mcpServers": {}},
    },
}


def test_with_trust_sets_only_that_key():
    original = json.loads(json.dumps(BIG))
    out = cfg().with_trust(BIG, "/srv/dev/alpha")
    expected = json.loads(json.dumps(BIG))
    expected["projects"]["/srv/dev/alpha"]["hasTrustDialogAccepted"] = True
    assert out == expected
    assert BIG == original, "the input was changed"
    assert out is not BIG and out["projects"] is not BIG["projects"]


def test_with_trust_creates_the_missing_project_entry():
    out = cfg().with_trust({"numStartups": 1, "projects": {"/a": {"x": 1}}}, "/srv/dev/new")
    assert out == {"numStartups": 1, "projects": {"/a": {"x": 1}, "/srv/dev/new": {"hasTrustDialogAccepted": True}}}


def test_with_trust_creates_projects_when_there_is_none():
    assert cfg().with_trust({"numStartups": 1}, "/srv/dev/new") == {
        "numStartups": 1, "projects": {"/srv/dev/new": {"hasTrustDialogAccepted": True}}}
    assert cfg().with_trust({}, "/srv/dev/new") == {"projects": {"/srv/dev/new": {"hasTrustDialogAccepted": True}}}


def test_with_trust_makes_the_folder_trusted_in():
    assert cfg().trusted_in(cfg().with_trust({}, "/srv/dev/new"), "/srv/dev/new") is True


# ---- merge_mcp_choice ------------------------------------------------------------------------

def test_merge_mcp_choice_adds_to_the_lists_and_keeps_other_keys():
    settings = {"permissions": {"allow": ["Bash(ls)"]}, "enabledMcpjsonServers": ["old"]}
    out = cfg().merge_mcp_choice(settings, ["a", "b"], ["c"])
    assert out == {"permissions": {"allow": ["Bash(ls)"]},
                   "enabledMcpjsonServers": ["old", "a", "b"], "disabledMcpjsonServers": ["c"]}
    assert settings == {"permissions": {"allow": ["Bash(ls)"]}, "enabledMcpjsonServers": ["old"]}, "input changed"


def test_merge_mcp_choice_into_empty_settings():
    out = cfg().merge_mcp_choice({}, ["a"], [])
    assert out["enabledMcpjsonServers"] == ["a"]
    assert not out.get("disabledMcpjsonServers")
    assert set(out) <= {"enabledMcpjsonServers", "disabledMcpjsonServers"}


def test_merge_mcp_choice_has_no_duplicates():
    out = cfg().merge_mcp_choice({"enabledMcpjsonServers": ["a"]}, ["a", "b", "b"], [])
    assert out["enabledMcpjsonServers"] == ["a", "b"]


def test_merge_mcp_choice_moves_a_name_from_one_list_to_the_other():
    settings = {"enabledMcpjsonServers": ["a", "b"], "disabledMcpjsonServers": ["c"]}
    out = cfg().merge_mcp_choice(settings, ["c"], ["a"])
    assert out["enabledMcpjsonServers"] == ["b", "c"]
    assert out["disabledMcpjsonServers"] == ["a"]


# ---- pending_mcp_servers ---------------------------------------------------------------------

def test_pending_mcp_servers_runs_claude_mcp_list_in_the_folder(host, tmp_path):
    work = host / "dev" / "proj"
    (work / ".mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    assert cfg().pending_mcp_servers(make_remote(), str(work)) == PENDING_NAMES
    [call] = [json.loads(l) for l in (tmp_path / "claude.log").read_text().splitlines()]
    assert call["argv"] == ["mcp", "list"]
    assert Path(call["cwd"]).resolve() == work.resolve()


def test_pending_mcp_servers_failure_is_a_session_error(host, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "broken")
    (host / "dev" / "proj" / ".mcp.json").write_text("{}", encoding="utf-8")
    with pytest.raises(sessions_mod().SessionError) as info:
        cfg().pending_mcp_servers(make_remote(), str(host / "dev" / "proj"))
    assert "something broke" in str(info.value)


def test_pending_mcp_servers_without_a_mcp_json_does_not_run_claude(host, tmp_path):
    """Project MCP servers only come from `.mcp.json`; no file, nothing to ask."""
    work = host / "dev" / "proj"
    assert not (work / ".mcp.json").exists()

    assert cfg().pending_mcp_servers(make_remote(), str(work)) == []

    assert not (tmp_path / "claude.log").exists(), "claude ran in a folder without .mcp.json"


def test_pending_mcp_servers_without_a_mcp_json_ignores_a_broken_claude(host, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "broken")
    assert cfg().pending_mcp_servers(make_remote(), str(host / "dev" / "proj")) == []
    assert not (tmp_path / "claude.log").exists()


def test_pending_mcp_servers_for_a_folder_that_does_not_exist_is_empty_without_running_claude(host, tmp_path):
    assert cfg().pending_mcp_servers(make_remote(), str(host / "dev" / "nowhere")) == []
    assert not (tmp_path / "claude.log").exists()


# ---- pending_mcp_servers: a .mcp.json in a parent folder (card k148) ----------------------------

# Recorded with Claude Code 2.1.355 (k148) in a throwaway tree, `claude mcp list` two folders below two
# .mcp.json files; the same lines came one level down, with the child or the parent a git root, and below
# and above the home folder.
PARENT_MCP_LIST = """\
Checking MCP server health…

hccs-grand: true - ⏸ Pending approval (run `claude` here and approve when asked)
hccs-mid: true - ⏸ Pending approval (run `claude` here and approve when asked)
"""
PARENT_NAMES = ["hccs-grand", "hccs-mid"]


def mcp_json(folder):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".mcp.json").write_text('{"mcpServers": {"hccs-mid": {"command": "true"}}}', encoding="utf-8")


def claude_calls(tmp_path):
    log = tmp_path / "claude.log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


@pytest.mark.parametrize("where, git_root", [
    ("home/dev/mono", False),
    ("home/dev", False),
    ("home", False),
    ("", False),
    ("home/dev/mono", True),
], ids=["parent", "grandparent", "home", "above_home", "child_is_a_git_root"])
def test_pending_mcp_servers_finds_a_mcp_json_in_any_parent_folder(host, tmp_path, where, git_root):
    child = host / "dev" / "mono" / "app"
    child.mkdir(parents=True)
    if git_root:
        (child / ".git").mkdir()
    mcp_json(tmp_path / where)
    (tmp_path / "mcp-list.txt").write_text(PARENT_MCP_LIST, encoding="utf-8")

    assert cfg().pending_mcp_servers(make_remote(), str(child)) == PARENT_NAMES

    [call] = claude_calls(tmp_path)
    assert call["argv"] == ["mcp", "list"]
    assert Path(call["cwd"]).resolve() == child.resolve(), "claude must run in the folder of the session"


@posix_only("a symbolic link needs a privilege on Windows")
def test_pending_mcp_servers_follows_a_symlinked_folder_to_its_real_parents(host, tmp_path):
    """Recorded (k148): `claude mcp list` in a link shows the servers above the link's target."""
    mcp_json(tmp_path / "other")
    (tmp_path / "other" / "app").mkdir()
    link = host / "dev" / "link"
    link.symlink_to(tmp_path / "other" / "app")

    assert cfg().pending_mcp_servers(make_remote(), str(link)) == PENDING_NAMES


def test_pending_mcp_servers_ignores_a_mcp_json_beside_or_below_the_folder(host, tmp_path):
    work = host / "dev" / "proj"
    mcp_json(work / "sub")
    mcp_json(host / "dev" / "sibling")

    assert cfg().pending_mcp_servers(make_remote(), str(work)) == []

    assert claude_calls(tmp_path) == []


def test_pending_mcp_servers_for_a_missing_folder_below_a_mcp_json_does_not_run_claude(host, tmp_path):
    mcp_json(host / "dev")

    assert cfg().pending_mcp_servers(make_remote(), str(host / "dev" / "nowhere")) == []

    assert claude_calls(tmp_path) == []


# ---- is_trusted ------------------------------------------------------------------------------

def test_is_trusted_without_a_config_file_is_false(host):
    assert not config_file(host).exists()
    assert cfg().is_trusted(make_remote(), "/srv/dev/alpha") is False


def test_is_trusted_reads_the_hosts_config(host):
    write_config(host, trusted(**{"/srv/dev": True, "/srv/other": False}))
    assert cfg().is_trusted(make_remote(), "/srv/dev/alpha") is True
    assert cfg().is_trusted(make_remote(), "/srv/other") is False
    assert cfg().is_trusted(make_remote(), "/srv/nowhere") is False


# ---- trust_folder ----------------------------------------------------------------------------

def test_trust_folder_sets_only_that_key_and_cleans_up(host):
    data = dict(json.loads(json.dumps(BIG)))
    f = write_config(host, data, mode=0o600)

    assert cfg().trust_folder(make_remote(), "/srv/dev/alpha") is None

    expected = json.loads(json.dumps(BIG))
    expected["projects"]["/srv/dev/alpha"]["hasTrustDialogAccepted"] = True
    assert json.loads(f.read_text(encoding="utf-8")) == expected
    assert not lock_dir(host).exists(), "the lock directory was left behind"
    assert leftovers(host) == [], "temp files were left behind"
    assert cfg().is_trusted(make_remote(), "/srv/dev/alpha") is True


@posix_only("Unix mode bits: a Windows file has no 0o600 or 0o640")
@pytest.mark.parametrize("mode", [0o600, 0o640])
def test_trust_folder_keeps_the_mode_of_the_file(host, mode):
    f = write_config(host, {"numStartups": 1}, mode=mode)
    cfg().trust_folder(make_remote(), "/srv/dev/alpha")
    assert stat.S_IMODE(f.stat().st_mode) == mode


def test_trust_folder_takes_values_as_data_never_as_shell(host, tmp_path):
    nasty = "/srv/dev/it's; touch %s/PWNED; echo \"$HOME\" `id`" % tmp_path
    write_config(host, {"numStartups": 1})

    cfg().trust_folder(make_remote(), nasty)

    assert json.loads(config_file(host).read_text(encoding="utf-8"))["projects"][nasty] == {
        "hasTrustDialogAccepted": True}
    assert not (tmp_path / "PWNED").exists(), "a value was run as shell"


def test_trust_folder_waits_for_a_lock_that_is_released(host):
    write_config(host, {"numStartups": 1})
    lock_dir(host).mkdir()
    timer = threading.Timer(0.6, lambda: os.rmdir(lock_dir(host)))
    timer.start()
    try:
        started = time.monotonic()
        cfg().trust_folder(make_remote(), "/srv/dev/alpha")
        assert time.monotonic() - started >= 0.4, "did not wait for the lock"
    finally:
        timer.cancel()
        timer.join()
    assert cfg().is_trusted(make_remote(), "/srv/dev/alpha") is True
    assert not lock_dir(host).exists()


def age_lock(home, seconds):
    t = time.time() - seconds
    os.utime(lock_dir(home), (t, t))


@pytest.mark.parametrize("age", [0, 30], ids=["fresh", "30s_old"])
def test_trust_folder_never_takes_over_a_lock_younger_than_a_minute(host, age):
    """Claude Code refreshes its own lock every few seconds; a young one is alive. The call waits
    (about 5 s, so this test is slow) and fails; file and lock stay as they were."""
    f = write_config(host, {"numStartups": 1, "marker": SENTINEL})
    before = f.read_bytes()
    lock_dir(host).mkdir()
    age_lock(host, age)

    with raises_real_error():
        cfg().trust_folder(make_remote(), "/srv/dev/alpha")

    assert lock_dir(host).is_dir(), "a young lock was taken over or removed"
    assert f.read_bytes() == before, "the file was written under somebody else's lock"
    assert leftovers(host) == []


@pytest.mark.parametrize("age", [70, 180], ids=["70s", "3min"])
def test_trust_folder_takes_over_a_lock_older_than_a_minute(host, age):
    """A lock older than a minute is stale (the other process died without giving it back)."""
    write_config(host, {"numStartups": 1})
    lock_dir(host).mkdir()
    age_lock(host, age)

    cfg().trust_folder(make_remote(), "/srv/dev/alpha")

    assert cfg().is_trusted(make_remote(), "/srv/dev/alpha") is True
    assert not lock_dir(host).exists(), "the lock was left behind"


def test_trust_folder_failed_write_removes_the_lock_and_keeps_the_file(host, monkeypatch):
    f = write_config(host, {"numStartups": 1, "marker": SENTINEL})
    before = f.read_bytes()
    inject(monkeypatch, fail="disk full")

    with raises_real_error():
        cfg().trust_folder(make_remote(), "/srv/dev/alpha")

    assert not lock_dir(host).exists(), "the lock stayed after a failed write"
    assert f.read_bytes() == before
    assert leftovers(host) == []


def test_trust_folder_raises_when_the_key_is_not_there_afterwards(host, monkeypatch):
    f = write_config(host, {"numStartups": 1, "marker": SENTINEL})
    before = f.read_bytes()
    inject(monkeypatch, swallow=True)  # the write "succeeds" and changes nothing

    with raises_real_error():
        cfg().trust_folder(make_remote(), "/srv/dev/alpha")

    assert not lock_dir(host).exists()
    assert f.read_bytes() == before


def test_trust_folder_writes_nothing_when_the_read_fails(host):
    config_file(host).mkdir()  # `cat` of a directory fails: the read fails

    with raises_real_error():
        cfg().trust_folder(make_remote(), "/srv/dev/alpha")

    assert config_file(host).is_dir() and list(config_file(host).iterdir()) == []
    assert not lock_dir(host).exists()
    assert leftovers(host) == []


@pytest.mark.parametrize("content", ["{not json", '["a list"]'], ids=["broken", "not_an_object"])
def test_trust_folder_never_overwrites_a_file_that_is_not_json_object(host, content):
    f = config_file(host)
    f.write_text(content, encoding="utf-8")

    with raises_real_error():
        cfg().trust_folder(make_remote(), "/srv/dev/alpha")

    assert f.read_text(encoding="utf-8") == content
    assert not lock_dir(host).exists()
    assert leftovers(host) == []


# ---- record_mcp_choice -----------------------------------------------------------------------

def settings_file(work):
    return work / ".claude" / "settings.local.json"


@pytest.fixture
def work(host):
    return host / "dev" / "proj"


def test_record_mcp_choice_creates_the_settings_file(host, work):
    assert not (work / ".claude").exists()

    assert cfg().record_mcp_choice(make_remote(), str(work), ["k68dummy", "db-tool"], []) is None

    data = json.loads(settings_file(work).read_text(encoding="utf-8"))
    assert data["enabledMcpjsonServers"] == ["k68dummy", "db-tool"]
    assert not data.get("disabledMcpjsonServers")
    assert sorted(p.name for p in (work / ".claude").iterdir()) == ["settings.local.json"], "temp file left"


def test_record_mcp_choice_disable(host, work):
    cfg().record_mcp_choice(make_remote(), str(work), [], ["k68dummy"])
    data = json.loads(settings_file(work).read_text(encoding="utf-8"))
    assert data["disabledMcpjsonServers"] == ["k68dummy"]
    assert not data.get("enabledMcpjsonServers")


def test_record_mcp_choice_merges_into_existing_settings(host, work):
    (work / ".claude").mkdir()
    settings_file(work).write_text(json.dumps({
        "permissions": {"allow": ["Bash(ls)"]}, "enabledMcpjsonServers": ["old", "k68dummy"],
        "disabledMcpjsonServers": ["web.docs"]}), encoding="utf-8")

    cfg().record_mcp_choice(make_remote(), str(work), ["k68dummy", "web.docs"], ["db-tool"])

    data = json.loads(settings_file(work).read_text(encoding="utf-8"))
    assert data["permissions"] == {"allow": ["Bash(ls)"]}
    assert data["enabledMcpjsonServers"] == ["old", "k68dummy", "web.docs"]
    assert data["disabledMcpjsonServers"] == ["db-tool"]


def test_record_mcp_choice_never_overwrites_a_broken_file(host, work):
    (work / ".claude").mkdir()
    settings_file(work).write_text("{broken", encoding="utf-8")

    with raises_real_error():
        cfg().record_mcp_choice(make_remote(), str(work), ["k68dummy"], [])

    assert settings_file(work).read_text(encoding="utf-8") == "{broken"
    assert sorted(p.name for p in (work / ".claude").iterdir()) == ["settings.local.json"]


def test_record_mcp_choice_takes_values_as_data_never_as_shell(host, tmp_path):
    # no separator and no drive colon in the folder's name: Windows file names hold neither (k127)
    odd = host / "dev" / re.sub(r"[/\\:]", "_", "it's; touch %s;PWNED" % tmp_path)
    odd.mkdir()
    value = "a'; touch %s/PWNED; '" % msys_path(tmp_path)  # a path a shell would follow on either platform

    cfg().record_mcp_choice(make_remote(), str(odd), [value], [])

    data = json.loads(settings_file(odd).read_text(encoding="utf-8"))
    assert data["enabledMcpjsonServers"] == [value]
    assert not (tmp_path / "PWNED").exists(), "a value was run as shell"


# ---- record_mcp_choice: the folder's own trust key for `enable` (card k148) ----------------------

# Seen with Claude Code 2.1.355 (k148): outside a git repository an enabled choice in a folder that only
# a parent's trust covers is ignored and the session hangs at the MCP dialog; `disable` settles it.


def git_mark(folder, kind="dir"):
    """`.git` as a repository has it (a folder), or as a worktree or submodule has it (a file)."""
    folder.mkdir(parents=True, exist_ok=True)
    if kind == "dir":
        (folder / ".git").mkdir()
    else:
        (folder / ".git").write_text("gitdir: /nowhere/.git/worktrees/x\n", encoding="utf-8")


def keys_trusted(*folders):
    return trusted(**{str(folder): True for folder in folders})


def file_state(f):
    """Content and identity: a rewrite through temp file and rename gives a new inode."""
    s = f.stat()
    return f.read_bytes(), s.st_ino, s.st_mtime_ns


def test_enable_below_a_trusted_parent_without_git_trusts_exactly_the_folder(host, work, monkeypatch):
    posix_pwd(monkeypatch)
    config = {"numStartups": 7, **keys_trusted(bash_path(host / "dev"))}
    write_config(host, config)

    cfg().record_mcp_choice(make_remote(), bash_path(work), ["k68dummy"], [])

    expected = json.loads(json.dumps(config))
    expected["projects"][bash_path(work)] = {"hasTrustDialogAccepted": True}
    assert json.loads(config_file(host).read_text(encoding="utf-8")) == expected


def test_disable_below_a_trusted_parent_without_git_writes_no_trust(host, work):
    f = write_config(host, keys_trusted(host / "dev"))
    before = file_state(f)

    cfg().record_mcp_choice(make_remote(), str(work), [], ["k68dummy"])

    assert file_state(f) == before


@pytest.mark.parametrize("kind", ["dir", "file"])
@pytest.mark.parametrize("root", ["dev/proj", "dev"], ids=["git_in_the_folder", "git_above"])
def test_enable_in_a_git_repository_below_a_trusted_folder_writes_no_trust(host, work, root, kind):
    git_mark(host / root, kind)
    f = write_config(host, keys_trusted(host))
    before = file_state(f)

    cfg().record_mcp_choice(make_remote(), str(work), ["k68dummy"], [])

    assert file_state(f) == before


def test_enable_below_a_trusted_repository_root_writes_no_trust(host, work):
    git_mark(host / "dev")
    f = write_config(host, keys_trusted(host / "dev"))
    before = file_state(f)

    cfg().record_mcp_choice(make_remote(), str(work), ["k68dummy"], [])

    assert file_state(f) == before


def test_enable_in_a_folder_with_its_own_trust_key_does_not_write_the_config(host, work):
    f = write_config(host, keys_trusted(host / "dev", work))
    before = file_state(f)

    cfg().record_mcp_choice(make_remote(), str(work), ["k68dummy"], [])

    assert file_state(f) == before


def test_enable_in_a_folder_nobody_trusts_writes_no_trust(host, work):
    f = write_config(host, keys_trusted(host / "elsewhere"))
    before = file_state(f)

    cfg().record_mcp_choice(make_remote(), str(work), ["k68dummy"], [])

    assert file_state(f) == before


# ---- is_trusted: inside a git repository trust stops at its root (card k149) --------------------

# Seen with Claude Code 2.1.355 (k149): a repository below a trusted folder is refused by `claude --bg`
# ("Workspace not trusted").


@pytest.fixture
def repo(host):
    """(folder above, repository root, folder two levels inside)."""
    above = host / "dev"
    root = above / "repo"
    inner = root / "pkg" / "app"
    inner.mkdir(parents=True)
    return above, root, inner


@pytest.mark.parametrize("kind", ["dir", "file"])
@pytest.mark.parametrize("asked", ["root", "inner"])
def test_is_trusted_ignores_a_key_above_the_repository_root(host, repo, kind, asked):
    above, root, inner = repo
    git_mark(root, kind)
    write_config(host, keys_trusted(above, host))

    assert cfg().is_trusted(make_remote(), str({"root": root, "inner": inner}[asked])) is False


@pytest.mark.parametrize("kind", ["dir", "file"])
@pytest.mark.parametrize("key", ["root", "between", "folder"])
def test_is_trusted_counts_the_keys_from_the_folder_up_to_the_repository_root(host, repo, key, kind):
    _above, root, inner = repo
    git_mark(root, kind)
    write_config(host, keys_trusted({"root": root, "between": inner.parent, "folder": inner}[key]))

    assert cfg().is_trusted(make_remote(), str(inner)) is True


def test_is_trusted_stops_at_the_nearest_repository(host, repo):
    """A nested repository (submodule, clone inside a clone): the outer root's key does not reach in."""
    _above, root, inner = repo
    git_mark(root)
    git_mark(inner.parent, "file")
    write_config(host, keys_trusted(root))

    assert cfg().is_trusted(make_remote(), str(inner)) is False


def test_is_trusted_without_a_repository_takes_any_existing_ancestor(host, repo):
    above, root, inner = repo
    git_mark(above / "other")  # a repository beside the folder changes nothing
    write_config(host, keys_trusted(host))

    assert cfg().is_trusted(make_remote(), str(inner)) is True


@posix_only("a symbolic link needs a privilege on Windows")
def test_is_trusted_finds_the_own_key_of_a_symlinked_repository(host, repo):
    """Asked with a link, `trust_folder` writes the key of the real path, and the next start, asking with
    the link again, finds it."""
    _above, root, _inner = repo
    git_mark(root)
    link = host / "link"
    link.symlink_to(root)

    cfg().trust_folder(make_remote(), str(link))

    assert cfg().is_trusted(make_remote(), str(link)) is True


def test_is_trusted_takes_an_empty_git_folder_as_a_root(host, repo):
    """No HEAD, nothing inside: Claude Code stops there all the same (seen with 2.1.355, k149)."""
    above, root, inner = repo
    (root / ".git").mkdir()

    write_config(host, keys_trusted(above))
    assert cfg().is_trusted(make_remote(), str(inner)) is False
    write_config(host, keys_trusted(root))
    assert cfg().is_trusted(make_remote(), str(inner)) is True


# ---- is_trusted: worktrees and submodules, as git itself lays them out (card k149) ---------------


def git(folder, *args):
    """Real git without the maintainer's configuration and without an outer repository's variables."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "protocol.file.allow=always", "-C", str(folder), *args],
                   env=env, check=True, capture_output=True)


def new_repo(folder):
    folder.mkdir(parents=True)
    git(folder, "init", "-q")
    git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


@pytest.fixture
def worktree(host):
    """(main repository root, root of its worktree, folder inside the worktree). The two lie under
    different parents, so that no key above one reaches the other."""
    main = new_repo(host / "dev" / "main")
    tree = host / "trees" / "topic"
    git(main, "worktree", "add", "-q", "--detach", str(tree))
    (tree / "pkg").mkdir()
    return main, tree, tree / "pkg"


@pytest.mark.parametrize("key", ["main_root", "own_root"])
@pytest.mark.parametrize("asked", ["root", "inner"])
def test_is_trusted_a_worktree_by_the_main_repositorys_root_key_or_its_own(host, worktree, key, asked):
    main, tree, inner = worktree
    write_config(host, keys_trusted({"main_root": main, "own_root": tree}[key]))

    assert cfg().is_trusted(make_remote(), str({"root": tree, "inner": inner}[asked])) is True


@pytest.mark.parametrize("key", ["dev", "trees"], ids=["above_the_main_repository", "above_the_worktree"])
def test_is_trusted_a_worktree_not_by_a_key_above_either_repository_folder(host, worktree, key):
    _main, _tree, inner = worktree
    write_config(host, keys_trusted(host / key))

    assert cfg().is_trusted(make_remote(), str(inner)) is False


def test_is_trusted_ignores_a_copied_git_file_the_main_repository_does_not_name(host, worktree):
    """Anyone can put a `.git` file into a folder; it must not borrow the main repository's trust."""
    main, tree, _inner = worktree
    copy = host / "trees" / "copy"
    copy.mkdir()
    (copy / ".git").write_bytes((tree / ".git").read_bytes())
    write_config(host, keys_trusted(main))

    assert cfg().is_trusted(make_remote(), str(copy)) is False


def test_is_trusted_a_submodule_not_by_the_outer_repositorys_key(host):
    library = new_repo(host / "src" / "library")
    outer = new_repo(host / "dev" / "outer")
    git(outer, "submodule", "add", "-q", str(library), "sub")
    assert (outer / "sub" / ".git").is_file(), "not the layout of a submodule"
    write_config(host, keys_trusted(outer))

    assert cfg().is_trusted(make_remote(), str(outer / "sub")) is False


# ---- trust through a symbolic link: the real path counts (card k149) ----------------------------

# Seen with Claude Code 2.1.355 (k149): a key spelled through a symbolic link never counts.


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("asked", ["link", "real"])
def test_is_trusted_ignores_a_key_spelled_through_a_symlink(host, work, asked):
    link = host / "link"
    link.symlink_to(work)
    write_config(host, keys_trusted(link))

    assert cfg().is_trusted(make_remote(), str({"link": link, "real": work}[asked])) is False


@posix_only("a symbolic link needs a privilege on Windows")
def test_is_trusted_looks_up_the_real_path_of_a_symlinked_folder(host, work):
    link = host / "link"
    link.symlink_to(work)
    write_config(host, keys_trusted(work))

    assert cfg().is_trusted(make_remote(), str(link)) is True


@posix_only("a symbolic link needs a privilege on Windows")
def test_trust_folder_through_a_symlink_writes_the_real_path_only(host, work):
    link = host / "link"
    link.symlink_to(work)
    write_config(host, {"numStartups": 1})

    cfg().trust_folder(make_remote(), str(link))

    assert json.loads(config_file(host).read_text(encoding="utf-8"))["projects"] == {
        str(work): {"hasTrustDialogAccepted": True}}


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("target", ["home", "above_home", "filesystem_root"])
def test_trust_folder_refuses_a_link_to_the_home_folder_or_above(host, tmp_path, target):
    """That trust would reach every project of the user."""
    link = host / "dev" / "innocent"
    link.symlink_to({"home": host, "above_home": tmp_path, "filesystem_root": Path("/")}[target])
    f = write_config(host, {"numStartups": 1})
    before = file_state(f)

    with raises_real_error():
        cfg().trust_folder(make_remote(), str(link))

    assert file_state(f) == before
    assert not lock_dir(host).exists()


def test_is_trusted_takes_one_ssh_call_in_a_repository(host, repo, monkeypatch):
    _above, root, inner = repo
    git_mark(root)
    write_config(host, keys_trusted(root))
    calls = []
    real = cfg().run

    def counting(remote, argv, **kw):
        calls.append(argv)
        return real(remote, argv, **kw)

    monkeypatch.setattr(cfg(), "run", counting)

    assert cfg().is_trusted(make_remote(), str(inner)) is True
    assert len(calls) == 1, calls


# ---- a made-up .git file borrows no trust (card k149) -------------------------------------------


@posix_only("the made-up files name posix paths")
@pytest.mark.parametrize("gitdir", ["fake", "worktrees/evil"], ids=["beside", "named_like_a_worktree"])
@pytest.mark.parametrize("spelled", ["absolute", "relative"])
def test_is_trusted_ignores_a_made_up_git_folder_inside_the_folder_itself(host, gitdir, spelled):
    """A download can carry all of it: `.git` names a folder of its own, that one names a trusted
    repository as its common directory and points back. The repository knows nothing of it."""
    main = new_repo(host / "dev" / "main")
    evil = host / "downloads" / "evil"
    fake = evil / gitdir
    fake.mkdir(parents=True)
    write_lf(evil / ".git", "gitdir: ./%s\n" % gitdir)
    paths = {"commondir": main / ".git", "gitdir": evil / ".git"}
    for name, target in paths.items():
        write_lf(fake / name, "%s\n" % (target if spelled == "absolute" else os.path.relpath(target, fake)))
    write_config(host, keys_trusted(main))

    assert cfg().is_trusted(make_remote(), str(evil)) is False


# ---- control characters in a folder path (card k149) --------------------------------------------


@posix_only("Windows allows no control character in a name")
@pytest.mark.parametrize("name", ["a\nb", "proj\n", "a\rb", "a\tb", "a\x1b[2Jb", "a\x7fb"],
                         ids=["newline", "trailing_newline", "return", "tab", "escape", "delete"])
@pytest.mark.parametrize("where", ["named", "real"])
def test_trust_folder_refuses_a_control_character_and_writes_nothing(host, name, where):
    """`where`: the path as given holds it, or only the target of a plainly named link. A trailing
    newline is the sharp case: `$(...)` drops it, and the answer is the sibling without it."""
    target = host / "dev" / name
    target.mkdir(parents=True)
    (host / "dev" / "proj").mkdir(exist_ok=True)
    link = host / "shortcut"
    link.symlink_to(target)
    f = write_config(host, {"numStartups": 1})
    before = file_state(f)

    with raises_real_error():
        cfg().trust_folder(make_remote(), str({"named": target, "real": link}[where]))

    assert file_state(f) == before
    assert not lock_dir(host).exists()


# ---- the k148 own-trust write stays on the path that was checked (card k149) --------------------


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("after", range(1, 9))
def test_record_mcp_choice_never_trusts_another_folder_than_the_checked_one(host, monkeypatch, after):
    """The link is pointed elsewhere after the `after`-th call to the host. Only a folder below the
    trusted one was ever checked and found covered; the other one must never get a trust key."""
    checked = host / "dev" / "checked"
    other = host / "elsewhere" / "other"
    checked.mkdir(parents=True)
    other.mkdir(parents=True)
    link = host / "shortcut"
    link.symlink_to(checked)
    write_config(host, keys_trusted(host / "dev"))
    calls = []
    real = cfg().run

    def retargeting(remote, argv, **kw):
        done = real(remote, argv, **kw)
        calls.append(argv)
        if len(calls) == after:
            link.unlink()
            link.symlink_to(other)
        return done

    monkeypatch.setattr(cfg(), "run", retargeting)

    try:
        cfg().record_mcp_choice(make_remote(), str(link), ["k68dummy"], [])
    except sessions_mod().SessionError:
        pass  # refusing because the folder changed is fine

    projects = json.loads(config_file(host).read_text(encoding="utf-8"))["projects"]
    assert set(projects) <= {str(host / "dev"), str(checked)}, projects


# ---- the walk up to the root (card k149) --------------------------------------------------------


@posix_only("reads the posix root")
@pytest.mark.parametrize("call, name", [("is_trusted", ".git"), ("pending_mcp_servers", ".mcp.json")])
def test_the_walk_to_the_root_never_tests_a_double_slash_path(host, work, monkeypatch, call, name):
    """`$d/.git` with d=/ is `//.git`, which Git-Bash reads as a network path."""
    traces = []
    real = cfg().run

    def tracing(remote, argv, **kw):
        done = real(remote, [argv[0], argv[1], "set -x\n" + argv[2], *argv[3:]], **kw)
        traces.append(done.err)
        return done

    monkeypatch.setattr(cfg(), "run", tracing)

    getattr(cfg(), call)(make_remote(), str(work))

    trace = "".join(traces)
    assert re.search(r"-[ef] /%s\b" % re.escape(name), trace), "the root was not looked at:\n" + trace
    assert "//" + name not in trace, trace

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
import stat
import threading
import time
from pathlib import Path

import pytest

from fakes import FAKE_SSH_WORDS, posix_only, profile_path_line, write_lf, write_script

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
    odd = host / "dev" / ("it's; touch %s;PWNED" % tmp_path).replace("/", "_")
    odd.mkdir()

    cfg().record_mcp_choice(make_remote(), str(odd), ["a'; touch %s/PWNED; '" % tmp_path], [])

    data = json.loads(settings_file(odd).read_text(encoding="utf-8"))
    assert data["enabledMcpjsonServers"] == ["a'; touch %s/PWNED; '" % tmp_path]
    assert not (tmp_path / "PWNED").exists(), "a value was run as shell"

"""k77: Windows paths below the tools: session matching, trust keys, scan roots, the home, the hook folder.
Not exercised on Windows.

Two layers. Pure functions (`sessions.sessions_for`, `claude_config.trusted_in/with_trust`) are called
directly. The functions that run on the host go through tests/fake_ssh_windows (the bootstrap side of the
protocol) with a throwaway HOME in tmp_path; no real Claude Code runs.

The "Git-Bash" of these tests is `gitbash` below: a script that runs /bin/bash and rewrites the throwaway
home in its stdout to the way Git-Bash spells the profile (`FAKE_WIN_HOME`, default `/c/Users/jo`). That is
the one thing it fakes: Git-Bash reports the profile as `/c/Users/jo` and the paths under it likewise.
Real Git-Bash also hands `C:/...` to `find` and `head` as they are; here a folder literally named `C:` in
the throwaway home stands for the drive, so `find C:/src` works on this machine. The worker's scan script
must therefore pass a `C:/...` root through to find as it is (or by a means that works the same here).

Choices of the test writer (the worker takes them; not requirements of the maintainer):
- `sessions.sessions_for(entry, sessions, home=None)` keeps its signature. A Windows entry is told by its
  path: `C:/...`, or `~/...` with a home of that form. The `cwd` of `claude agents --json` is taken in any
  spelling (`C:\\...`, `c:/...`, trailing separator). Matching a folder ignores case, as NTFS does: a miss
  would leave a running session unmatched and unmanaged; a false match needs two folders that differ in
  case only. A posix entry still matches exactly (case-sensitive).
- `claude_config.trusted_in(config, path)` and `with_trust(config, path)` take a drive path in any spelling
  (`C:\\...`, `c:/...`); the key written and compared is `C:/...`. Only the drive letter is case-blind: the
  rest of a key is compared as Claude Code wrote it (a wrong "trusted" would send a session to the trust
  dialog; a wrong "not trusted" costs one more write of a key). A `/c/...` path is a plain posix path to
  these functions: only the tools, which know the host, turn it into `C:/...` first.
- `sessions.remote_home` on a Windows remote returns the profile as `C:/Users/jo`, whether bash says
  `/c/Users/jo`, `C:/Users/jo` or `C:\\Users\\jo`; a non-absolute answer is a SessionError as on posix.
- `discovery.scan_projects` on a Windows remote normalises each root (`paths.norm_windows`), skips a root
  that cannot be placed (relative, UNC) without an error and still scans the others, and returns each
  candidate path as `C:/...` (what Git-Bash prints as `/c/...` comes back as `C:/...`), each folder once.
- `permissions.install` needs no change: with `$HOME` the profile, `~/.local/state/...` lands under it,
  Git-Bash prints it as `/c/Users/jo/...` (accepted by the `startswith("/")` check) and the hook command
  names that folder.
"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

from fakes import (bash_path, 
    FAKE_SSH_WINDOWS_WORDS,
    FAKE_SSH_WORDS,
    colon_names,
    posix_only,
    msys_path,
    profile_path_line,
    write_lf,
    write_script,
)

TESTS = Path(__file__).resolve().parent.parent
HOST = "win1"

GITBASH = """#!/bin/bash
# stands for Git-Bash: /bin/bash, and the throwaway home spelled the way Git-Bash spells the profile
set -o pipefail
repl=$(printf '%s' "$FAKE_WIN_HOME" | sed 's/[\\\\&#]/\\\\&/g')
/bin/bash "$@" | sed -z "s#$FAKE_REAL_HOME#$repl#g"
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    gitbash = tmp_path / "gitbash"
    write_script(gitbash, GITBASH)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FAKE_REAL_HOME", msys_path(home))
    monkeypatch.setenv("FAKE_WIN_HOME", "/c/Users/jo")
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    for var in ("FAKE_SSH_MODE", "FAKE_SSH_COLLAPSE", "FAKE_GIT_HKLM", "FAKE_GIT_HKCU"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    sys.path.insert(0, str(TESTS))
    return home


def win_remote(tmp_path):
    from claude_code_sessions.remote import Remote

    return Remote(host=HOST, ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash=str(tmp_path / "gitbash"))


@pytest.fixture
def remote(box, tmp_path):
    return win_remote(tmp_path)


def entry(path):
    from claude_code_sessions.registry import Entry

    return Entry(name="p", host=HOST, path=path, description="d")


def listed(*cwds):
    from claude_code_sessions.sessions import SessionInfo

    return [SessionInfo(id="%08x" % i, cwd=cwd) for i, cwd in enumerate(cwds)]


# --- sessions_for: claude agents reports cwd as C:\... ---------------------------------------


@pytest.mark.parametrize("cwd", [
    r"C:\Users\jo\proj",
    "C:/Users/jo/proj",
    "C:/Users/jo/proj/",
    "C:\\Users\\jo\\proj\\",
    r"c:\Users\jo\proj",
    r"C:\users\JO\Proj",
    r"c:\USERS\jo\PROJ",
])
def test_a_session_whose_cwd_is_a_windows_path_belongs_to_the_entry(cwd):
    from claude_code_sessions import sessions

    [found] = sessions.sessions_for(entry("C:/Users/jo/proj"), listed(cwd))
    assert found.cwd == cwd


@pytest.mark.parametrize("cwd", [
    r"C:\Users\jo\proj2",
    r"C:\Users\jo",
    r"C:\Users\jo\proj\sub",
    r"D:\Users\jo\proj",
    r"C:\Users\jo\pro",
    "/c/Users/jo/proj",
    "",
])
def test_other_folders_do_not_match_a_windows_entry(cwd):
    from claude_code_sessions import sessions

    assert sessions.sessions_for(entry("C:/Users/jo/proj"), listed(cwd)) == []


@pytest.mark.parametrize("home", ["C:/Users/jo", "C:/Users/jo/"])
def test_a_tilde_entry_on_a_windows_host_matches_through_the_profile(home):
    from claude_code_sessions import sessions

    found = sessions.sessions_for(entry("~/dev/proj"), listed(r"c:\Users\jo\dev\proj", r"C:\Users\jo\dev\x"),
                                  home=home)
    assert [s.cwd for s in found] == [r"c:\Users\jo\dev\proj"]


def test_a_windows_session_without_cwd_matches_nothing():
    from claude_code_sessions import sessions
    from claude_code_sessions.sessions import SessionInfo

    assert sessions.sessions_for(entry("C:/Users/jo/proj"), [SessionInfo(id="aabbccdd", cwd=None)]) == []


def test_a_posix_entry_still_matches_exactly_with_its_case():
    from claude_code_sessions import sessions

    found = sessions.sessions_for(entry("/home/jo/Proj"), listed("/home/jo/Proj", "/home/jo/proj", "/HOME/jo/Proj"))
    assert [s.cwd for s in found] == ["/home/jo/Proj"]


# --- trust keys: the form of ~/.claude.json on Windows, C:/Users/jo/proj ---------------------

TRUSTED = {"hasTrustDialogAccepted": True}
SPELLINGS = [r"C:\Users\jo\proj", "c:/Users/jo/proj", "C:/Users/jo/proj/", r"c:\Users\jo\proj" + "\\"]


@pytest.mark.parametrize("folder", SPELLINGS)
def test_a_parent_key_covers_the_folder_whichever_spelling_it_was_given_in(folder):
    from claude_code_sessions import claude_config

    assert claude_config.trusted_in({"projects": {"C:/Users/jo": TRUSTED}}, folder)
    assert claude_config.trusted_in({"projects": {"C:/Users/jo/proj": TRUSTED}}, folder)
    assert claude_config.trusted_in({"projects": {"C:/": TRUSTED}}, folder)


@pytest.mark.parametrize("key", ["C:/Users/jo", "c:/Users/jo", r"C:\Users\jo", "C:/Users/jo/", "c:/Users/jo/"])
def test_a_key_in_another_spelling_still_covers_it(key):
    from claude_code_sessions import claude_config

    assert claude_config.trusted_in({"projects": {key: TRUSTED}}, "C:/Users/jo/proj")


@pytest.mark.parametrize("key", ["C:/Users/jo/pro", "C:/Users/j", "C:/Users/jo/proj2", "D:/Users/jo",
                                 "C:/Users/jo/proj/sub", "C:/users/jo", "/c/Users/jo"])
def test_other_keys_do_not_cover_it(key):
    from claude_code_sessions import claude_config

    assert not claude_config.trusted_in({"projects": {key: TRUSTED}}, "C:/Users/jo/proj")


def test_an_untrusted_parent_key_covers_nothing():
    from claude_code_sessions import claude_config

    assert not claude_config.trusted_in({"projects": {"C:/Users/jo": {"hasTrustDialogAccepted": False}}},
                                        r"C:\Users\jo\proj")


@pytest.mark.parametrize("folder", SPELLINGS)
def test_with_trust_writes_the_one_key_whichever_spelling(folder):
    from claude_code_sessions import claude_config

    old = {"numStartups": 3, "projects": {"C:/Users/jo/other": {"allowedTools": []}}}
    new = claude_config.with_trust(old, folder)
    assert list(new["projects"]) == ["C:/Users/jo/other", "C:/Users/jo/proj"], new
    assert new["projects"]["C:/Users/jo/proj"] == TRUSTED
    assert new["numStartups"] == 3 and new["projects"]["C:/Users/jo/other"] == {"allowedTools": []}


@pytest.mark.parametrize("folder", SPELLINGS)
def test_with_trust_keeps_the_settings_of_an_existing_key_and_adds_no_second_one(folder):
    from claude_code_sessions import claude_config

    new = claude_config.with_trust({"projects": {"C:/Users/jo/proj": {"allowedTools": ["Bash"]}}}, folder)
    assert new["projects"] == {"C:/Users/jo/proj": {"allowedTools": ["Bash"], "hasTrustDialogAccepted": True}}


def test_a_posix_key_is_written_as_given():
    from claude_code_sessions import claude_config

    assert list(claude_config.with_trust({}, "/srv/dev/alpha")["projects"]) == ["/srv/dev/alpha"]
    assert claude_config.trusted_in({"projects": {"/srv/dev": TRUSTED}}, "/srv/dev/alpha")
    assert not claude_config.trusted_in({"projects": {"/srv/Dev": TRUSTED}}, "/srv/dev/alpha")


def test_trust_on_a_windows_host_writes_and_reads_the_key_in_the_host_file(remote, box):
    from claude_code_sessions import claude_config

    (box / ".claude.json").write_text(json.dumps({"projects": {"C:/Users/jo/other": TRUSTED}}), encoding="utf-8")
    assert not claude_config.is_trusted(remote, "C:/Users/jo/proj")
    claude_config.trust_folder(remote, "C:/Users/jo/proj")
    assert claude_config.is_trusted(remote, "C:/Users/jo/proj")
    assert claude_config.is_trusted(remote, r"c:\Users\jo\proj\sub")
    data = json.loads((box / ".claude.json").read_text(encoding="utf-8"))
    assert data["projects"]["C:/Users/jo/proj"] == TRUSTED
    assert data["projects"]["C:/Users/jo/other"] == TRUSTED
    assert sorted(data["projects"]) == ["C:/Users/jo/other", "C:/Users/jo/proj"]


def test_trust_on_a_windows_host_for_a_backslash_folder_writes_the_forward_slash_key(remote, box):
    from claude_code_sessions import claude_config

    claude_config.trust_folder(remote, r"C:\Users\jo\proj")
    data = json.loads((box / ".claude.json").read_text(encoding="utf-8"))
    assert list(data["projects"]) == ["C:/Users/jo/proj"]


def test_a_parent_key_in_the_host_file_means_trusted(remote, box):
    from claude_code_sessions import claude_config

    (box / ".claude.json").write_text(json.dumps({"projects": {"C:/Users/jo": TRUSTED}}), encoding="utf-8")
    assert claude_config.is_trusted(remote, r"C:\Users\jo\proj")


# --- the profile as the host's home ------------------------------------------------------------

# --- k149: inside a git repository trust stops at its root -------------------------------------

# Real Git-Bash spells a folder of the profile `/c/Users/jo/...` with `pwd -P` and `C:/Users/jo/...` with
# `pwd -W`. Here that folder lies in `<home>/C:/Users/jo`: this gitbash spells the prefix back in the output,
# and brings the `pwd -W` that /bin/bash does not have.
PWD_W = r'''pwd() {
  if [ "$1" != -W ]; then builtin pwd "$@"; return; fi
  local p; p=$(builtin pwd -P)
  case $p in
    "$FAKE_REAL_HOME"/C:/*) printf '%s\n' "${p#"$FAKE_REAL_HOME"/}" ;;
    "$FAKE_REAL_HOME"*) printf 'C:/Users/jo%s\n' "${p#"$FAKE_REAL_HOME"}" ;;
    *) printf '%s\n' "$p" ;;
  esac
}
export -f pwd
'''
GITBASH_DRIVE = GITBASH.replace(
    'sed -z "s#', 'sed -z -e "s#$FAKE_REAL_HOME/C:/Users/jo#/c/Users/jo#g" -e "s#').replace(
    "/bin/bash \"$@\"", PWD_W + "/bin/bash \"$@\"")


@colon_names()
@pytest.mark.parametrize("folder", ["C:/Users/jo/dev/repo/pkg", r"c:\Users\jo\dev\repo\pkg"],
                         ids=["slash", "backslash"])
@pytest.mark.parametrize("kind", ["dir", "file", "none"])
@pytest.mark.parametrize("key, in_repo", [("C:/Users/jo/dev", False), ("C:/Users/jo/dev/repo", True)],
                         ids=["above_root", "root"])
def test_trust_on_a_windows_host_stops_at_the_repository_root(remote, box, tmp_path, folder, kind, key, in_repo):
    from claude_code_sessions import claude_config
    from claude_code_sessions.paths import norm_windows

    write_script(tmp_path / "gitbash", GITBASH_DRIVE)
    root = box / "C:" / "Users" / "jo" / "dev" / "repo"
    (root / "pkg").mkdir(parents=True)
    if kind == "dir":
        (root / ".git").mkdir()
    elif kind == "file":
        (root / ".git").write_text("gitdir: C:/nowhere\n", encoding="utf-8")
    (box / ".claude.json").write_text(json.dumps({"projects": {key: TRUSTED}}), encoding="utf-8")

    # tools.start hands over the folder as C:/...; a backslash spelling is normalised there too
    expected = True if kind == "none" else in_repo
    assert claude_config.is_trusted(remote, norm_windows(folder)) is expected



@pytest.mark.parametrize("said", ["/c/Users/jo", "/C/Users/jo", "C:/Users/jo", "C:\\Users\\jo", "c:/Users/jo/"])
def test_remote_home_of_a_windows_host_is_the_profile_as_c_colon_slash(remote, monkeypatch, said):
    from claude_code_sessions import sessions

    monkeypatch.setenv("FAKE_WIN_HOME", said)
    assert sessions.remote_home(remote) == "C:/Users/jo"


@pytest.mark.parametrize("said", ["jo", "", "/home/jo", "//server/share/jo"])
def test_remote_home_of_a_windows_host_that_is_no_profile_is_an_error(remote, monkeypatch, said):
    from claude_code_sessions import sessions

    monkeypatch.setenv("FAKE_WIN_HOME", said)
    with pytest.raises(sessions.SessionError):
        sessions.remote_home(remote)


def test_remote_home_of_a_posix_host_is_still_what_bash_says(box):
    from claude_code_sessions import sessions
    from claude_code_sessions.remote import Remote

    assert sessions.remote_home(Remote(host=HOST, ssh=FAKE_SSH_WORDS)) == bash_path(box)


# --- scan: roots in any spelling, results as C:/... --------------------------------------------


def project(root, name, text="# Projekt\n"):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "CLAUDE.md").write_text(text, encoding="utf-8")


def paths_of(found):
    return sorted(c.path for c in found)


def test_scan_of_a_windows_host_gives_the_profile_roots_back_as_c_colon_slash(remote, box):
    from claude_code_sessions import discovery

    project(box / "dev", "alpha", "# Alpha\nPflegt alpha\n")
    project(box / "dev", "beta")
    found = discovery.scan_projects(remote, ["~/dev"])
    assert paths_of(found) == ["C:/Users/jo/dev/alpha", "C:/Users/jo/dev/beta"]
    assert [c.claude_md_head for c in found if c.path.endswith("alpha")] == ["# Alpha\nPflegt alpha\n"]


@colon_names()
@pytest.mark.parametrize("root", ["C:/src", r"C:\src", "c:/src", "C:/src/", r"c:\src" + "\\", "/c/src"])
def test_scan_of_a_windows_host_takes_a_drive_root_in_any_spelling(remote, box, root):
    from claude_code_sessions import discovery

    project(box / "C:" / "src", "proj")
    project(box / "C:" / "other", "elsewhere")
    assert paths_of(discovery.scan_projects(remote, [root])) == ["C:/src/proj"]


@colon_names()
@pytest.mark.parametrize("root", ["C:/", "C:\\", "c:/", "/c/", "/c"])
def test_scan_of_the_drive_root_is_not_silently_empty(remote, box, root):
    from claude_code_sessions import discovery

    project(box / "C:", "top")
    project(box / "C:" / "src", "proj")
    assert paths_of(discovery.scan_projects(remote, [root])) == ["C:/src/proj", "C:/top"]


@colon_names()
def test_scan_of_a_windows_host_mixes_roots_and_lists_a_folder_once(remote, box):
    from claude_code_sessions import discovery

    project(box / "dev", "alpha")
    project(box / "C:" / "src", "proj")
    found = discovery.scan_projects(remote, ["~/dev", "C:/src", r"c:\src", "C:/src/"])
    assert paths_of(found) == ["C:/Users/jo/dev/alpha", "C:/src/proj"]


@pytest.mark.parametrize("bad", ["dev", r"dev\sub", "C:x", r"\\server\share", "//server/share", "/srv/dev", ""])
def test_scan_of_a_windows_host_skips_a_root_it_cannot_place_and_scans_the_rest(remote, box, bad):
    from claude_code_sessions import discovery

    project(box / "dev", "alpha")
    project(box / "dev" / "sub", "deep")
    found = discovery.scan_projects(remote, [bad, "~/dev"])
    assert paths_of(found) == ["C:/Users/jo/dev/alpha", "C:/Users/jo/dev/sub/deep"]


@colon_names()
def test_find_project_on_a_windows_host_names_the_c_colon_slash_folder(remote, box):
    from claude_code_sessions import discovery
    from claude_code_sessions.registry import Host

    project(box / "C:" / "src", "proj")
    project(box / "dev", "proj")
    host = Host(alias=HOST, search_roots=["C:/src", "~/dev"], commands=["claude"], os="windows", bash=remote.bash)
    found = discovery.find_project([(host, remote)], "proj")
    assert sorted(found) == [(HOST, "C:/Users/jo/dev/proj"), (HOST, "C:/src/proj")]


# --- the hook folder under the profile ---------------------------------------------------------


def test_the_hook_files_land_under_the_profile_and_the_settings_name_that_folder(remote, box):
    from claude_code_sessions import permissions

    settings = permissions.install(remote)
    # k77: the path goes to a native program as an argument (`--settings`), so `C:/...`, not the
    # Git-Bash spelling `/c/...`; the hook command, read by Git-Bash, keeps `/c/...`.
    folder = "/c/Users/jo/.local/state/hermes-claude-code-sessions"
    assert settings == "C:/Users/jo/.local/state/hermes-claude-code-sessions/hook-settings.json"
    real = box / ".local" / "state" / "hermes-claude-code-sessions"
    assert (real / "permission-hook.sh").is_file() and (real / "spool").is_dir()
    command = json.loads((real / "hook-settings.json").read_text(encoding="utf-8"))[
        "hooks"]["PermissionRequest"][0]["hooks"][0]["command"]
    assert folder + "/permission-hook.sh" in command, command


@posix_only("Unix mode bits: a Windows folder has no 0o700")
def test_the_hook_folder_under_the_profile_is_closed_to_group_and_others(remote, box):
    from claude_code_sessions import permissions

    permissions.install(remote)
    real = box / ".local" / "state" / "hermes-claude-code-sessions"
    assert oct(os.stat(real).st_mode & 0o777) == "0o700"


# --- k77 step 7: a Windows start runs claude natively through the bootstrap ----------------------
#
# Decision of the main agent (card k77, step 6): `claude --bg` is started by the bootstrap itself, no
# Git-Bash and no MSYS switches (Git-Bash would rewrite a `/`-prompt or a `/c/...` path, and the
# switches leaked into the daemon every later session shares). This reverses the step-3 tests that
# started claude through Git-Bash (`claude_log` with a claude on Git-Bash's PATH and a `~/proj` entry).
# The fake plays the bootstrap (tests/fake_ssh_windows): it starts the header's exe with the header's
# arguments in the header's folder; a folder `C:/Users/jo/proj` is a real relative folder under the
# directory these tests chdir to, standing for the drive. The fake rewrites nothing, so what arrives
# is what the plugin put in the header; the live run on Windows proves the rest.
#
# Choices of the test writer (the worker takes them):
# - header exe is the command as the user registered it (`claude`), not a resolved path: the bootstrap
#   starts it by PATH (measured: bare `claude` is found), and a resolve would cost an ssh call. The
#   start is one header, so one call;
# - header cwd is the entry's folder as `C:/...`; args are `list2cmdline(sessions.start_argv(...)[1:])`;
# - `remote.run_native` takes a keyword `cwd` for it (tests/unit/test_remote_windows.py);
# - the Git-Bash calls (`claude agents`, stop, rm, logs, the messenger) keep their header: exe =
#   `Remote.bash`, args `-lc BASH_READER`.

FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
log = {"argv": argv, "cwd": os.getcwd(), "home": os.environ.get("HOME"),
       "msys": [os.environ.get("MSYS_NO_PATHCONV"), os.environ.get("MSYS2_ARG_CONV_EXCL")]}
if argv[:1] == ["-p"]:
    log["stdin"] = sys.stdin.read()
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as fh:
    fh.write(json.dumps(log) + "\\n")
if argv[:1] == ["--bg"]:
    sys.stdout.write("backgrounded \\u00b7 4d925968\\n")
elif argv[:2] == ["agents", "--json"]:
    sys.stdout.write("[]\\n")
elif argv[:1] == ["logs"]:
    sys.stdout.write("some terminal output\\n")
"""

SETTINGS = "C:/Users/jo/.local/state/hermes-claude-code-sessions/hook-settings.json"


@pytest.fixture
def claude_log(box, tmp_path, monkeypatch):
    """A `claude` that logs argv, cwd, HOME and the MSYS switches. It is on the fake's PATH (the native
    start) and on Git-Bash's (login profile of the throwaway home). The directory the tests run in
    holds `C:/Users/jo/proj`, the folder a native start is made in."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    claude = bindir / "claude"
    write_script(claude, FAKE_CLAUDE)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    write_lf(box / ".bash_profile", profile_path_line(bindir))
    drive = tmp_path / "drive"
    (drive / "C:" / "Users" / "jo" / "proj").mkdir(parents=True)
    monkeypatch.chdir(drive)
    log = tmp_path / "claude.log"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("FAKE_SSH_HEADERS", str(tmp_path / "headers.log"))
    monkeypatch.delenv("MSYS_NO_PATHCONV", raising=False)
    monkeypatch.delenv("MSYS2_ARG_CONV_EXCL", raising=False)
    return log


def claude_calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()]


def sent_headers(tmp_path):
    sys.path.insert(0, str(TESTS))
    import winboot

    path = tmp_path / "headers.log"
    return [winboot.decode_header(line) for line in path.read_bytes().splitlines()] if path.exists() else []


def start_on_windows(remote, prompt, hook_settings=SETTINGS, path="C:/Users/jo/proj", **kw):
    from claude_code_sessions import sessions

    return sessions.start(remote, entry(path), prompt, command="claude", permission_mode="auto",
                          name="hermes-p-1a2b", hook_settings=hook_settings, **kw)


@colon_names()
def test_a_windows_start_sends_a_native_header_without_git_bash(remote, claude_log, tmp_path):
    import dataclasses

    from claude_code_sessions import sessions

    sys.path.insert(0, str(TESTS))
    import winboot

    note = "Hermes started this; 'quotes' $HOME"
    e = dataclasses.replace(entry("C:/Users/jo/proj"), model="sonnet")
    short = sessions.start(remote, e, "do the thing", command="claude", permission_mode="auto",
                           name="hermes-p-1a2b", hook_settings=SETTINGS, append_system_prompt=note)
    assert short == "4d925968"
    [(exe, argstr, cwd, _marker)] = sent_headers(tmp_path)
    assert exe == "claude", exe                       # the command as registered, started by PATH
    assert exe != remote.bash and "-lc" not in argstr  # no Git-Bash in the header
    assert cwd == "C:/Users/jo/proj", cwd
    args = winboot.split_command_line(argstr)
    assert args == ["--bg", "-n", "hermes-p-1a2b", "--permission-mode", "auto", "--settings", SETTINGS,
                    "--model", "sonnet", "--append-system-prompt", note, "--", "do the thing"], args
    [seen] = claude_calls(claude_log)
    assert seen["argv"] == args
    assert seen["cwd"].endswith("/C:/Users/jo/proj"), seen["cwd"]


@pytest.mark.parametrize("prompt", [
    "/agent-construction-kit:agent-setup",
    "/tmp/x is a path, answer OK",
    "/c/Users/jo/proj and C:/x",
    "Gr\u00fc\u00dfe 'a' \"b\" $HOME `x` & %PATH%",
    "tail\\",
    'q\\"q "" \\\\"',
    "line1\nline2\n\n  indented",
    "--model evil",
    "".join("block %d: /x \"q\" \\\\ '\u00e4' $v & |\n" % i for i in range(600))[:14000],
], ids=["slash-command", "slash-path", "posix-and-drive-paths", "quoting-trap", "trailing-backslash",
        "quotes-and-backslashes", "newlines", "looks-like-a-flag", "14000-chars"])
@colon_names()
def test_the_prompt_of_a_windows_start_arrives_exactly(remote, claude_log, prompt):
    start_on_windows(remote, prompt)
    [seen] = claude_calls(claude_log)
    assert seen["argv"][-2:] == ["--", prompt]


def test_the_14000_character_prompt_is_really_that_long():
    prompt = "".join("block %d: /x \"q\" \\\\ '\u00e4' $v & |\n" % i for i in range(600))[:14000]
    assert len(prompt) == 14000


@colon_names()
def test_a_windows_start_environment_is_the_hosts_own(remote, claude_log, tmp_path, monkeypatch):
    # the plugin adds no variable for the native start: the user's HOME is still the user's, and the
    # MSYS switches are absent (the bootstrap script itself is pinned in test_remote_windows)
    decoy = tmp_path / "users-own-home"
    decoy.mkdir()
    monkeypatch.setenv("FAKE_USER_HOME", str(decoy))
    start_on_windows(remote, "los")
    [seen] = claude_calls(claude_log)
    assert seen["home"] == str(decoy) and seen["msys"] == [None, None], seen


@colon_names()
def test_the_hook_settings_from_install_reach_claude_on_a_windows_host_as_a_drive_path(remote, claude_log, tmp_path):
    # replaces step 3's test of the same claim for the Git-Bash start
    from claude_code_sessions import permissions

    start_on_windows(remote, "los", permissions.install(remote))
    [seen] = claude_calls(claude_log)
    argv = seen["argv"]
    assert argv[argv.index("--settings") + 1] == SETTINGS


@colon_names()
def test_start_on_a_windows_host_never_passes_a_git_bash_path_as_settings(claude_log):
    # kept from step 3, now over the native start: a Git-Bash path handed over arrives as a drive path
    from claude_code_sessions.remote import Remote

    remote = Remote(host=HOST, ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash="/bin/bash")
    start_on_windows(remote, "los", "/c/Users/jo/hook-settings.json")
    [seen] = claude_calls(claude_log)
    argv = seen["argv"]
    assert argv[argv.index("--settings") + 1] == "C:/Users/jo/hook-settings.json"


@colon_names()
def test_a_windows_start_is_one_call_and_the_start_error_paths_still_work(remote, claude_log, tmp_path):
    from claude_code_sessions import sessions

    start_on_windows(remote, "los")
    assert len(sent_headers(tmp_path)) == 1     # no resolve of the exe, no second call
    # a claude that says the workspace is not trusted: the same StartError("untrusted") as on posix
    claude = tmp_path / "bin" / "claude"
    claude.write_text("#!/bin/sh\necho 'Workspace not trusted' >&2\nexit 1\n")
    with pytest.raises(sessions.StartError) as caught:
        start_on_windows(remote, "los")
    assert caught.value.kind == "untrusted"


def test_a_start_on_a_posix_host_passes_the_settings_path_as_it_is():
    from claude_code_sessions import sessions

    argv = sessions.start_argv("claude", name="n", permission_mode="auto",
                               hook_settings="/home/jo/.local/state/x/hook-settings.json",
                               prompt="/foo", model=None)
    assert argv[argv.index("--settings") + 1] == "/home/jo/.local/state/x/hook-settings.json"
    assert argv[-2:] == ["--", "/foo"]


@colon_names()
@pytest.mark.parametrize("command", ["claude_with_minimax", "claude_with_x"])
def test_a_wrapper_command_in_sessions_start_on_a_windows_host_sends_nothing(remote, claude_log, tmp_path, command):
    # backstop under the tool's check: wrappers are bash scripts and .cmd shims on Windows, not startable
    # natively. Which exception is the worker's choice; nothing reaches the host.
    from claude_code_sessions import sessions

    with pytest.raises((ValueError, sessions.SessionError)):
        sessions.start(remote, entry("C:/Users/jo/proj"), "los", command=command, permission_mode="auto",
                       name="hermes-p-1a2b", hook_settings=SETTINGS)
    assert sent_headers(tmp_path) == []


# --- the Git-Bash calls stay Git-Bash calls -------------------------------------------------------


def _agents(remote):
    from claude_code_sessions import sessions

    return sessions.list_sessions(remote)


def _stop(remote):
    from claude_code_sessions import sessions

    return sessions.stop(remote, "4d925968")


def _remove(remote):
    from claude_code_sessions import sessions

    return sessions.remove(remote, "4d925968")


def _logs(remote):
    from claude_code_sessions import sessions

    return sessions.read_logs(remote, "4d925968")


def _message(remote):
    from claude_code_sessions import messenger

    return messenger.start_delivery(remote, "some agent [ab12cd]", "hallo", command="claude", timeout_s=10).close()


@pytest.mark.parametrize("call, argv", [
    (_agents, ["agents", "--json"]), (_stop, ["stop", "4d925968"]), (_remove, ["rm", "4d925968"]),
    (_logs, ["logs", "4d925968"]), (_message, ["-p"]),
], ids=["agents", "stop", "rm", "logs", "messenger"])
@colon_names()
def test_agents_stop_rm_logs_and_the_messenger_still_go_through_git_bash(remote, claude_log, tmp_path, call, argv):
    import subprocess

    call(remote)
    [(exe, argstr, _cwd, _marker)] = sent_headers(tmp_path)
    assert exe == remote.bash, exe
    assert argstr == subprocess.list2cmdline(["-lc", remote_mod().BASH_READER]), argstr
    [seen] = claude_calls(claude_log)
    assert seen["argv"][:len(argv)] == argv, seen
    assert seen["msys"] == [None, None]


def remote_mod():
    from claude_code_sessions import remote

    return remote


def test_the_plugin_scripts_of_a_windows_host_see_the_profile_as_home_through_the_reader(remote, box, tmp_path,
                                                                                         monkeypatch):
    # k77 step 7: with the user's own HOME elsewhere, remote_home and the hook folder are still the profile
    from claude_code_sessions import permissions, sessions

    decoy = tmp_path / "users-own-home"
    decoy.mkdir()
    monkeypatch.setenv("FAKE_USER_HOME", str(decoy))
    assert sessions.remote_home(remote) == "C:/Users/jo"
    permissions.install(remote)
    assert (box / ".local" / "state" / "hermes-claude-code-sessions" / "permission-hook.sh").is_file()
    assert not (decoy / ".local").exists()


# --- k84 (step 1, red): text rules of norm_windows ---------------------------------------------
#
# Decisions of the test writer (card k84 (a), [Vorschlag, k39]; the worker takes them):
# - B: a component that ends in a dot or a space (not `.`/`..`) and a component with a `:` (an NTFS stream
#   such as `::$INDEX_ALLOCATION`) is rejected with a ValueError that names the path and the reason, not
#   stripped: Win32 trims only some of these, so `C:/Users/jo.` could be the profile `C:/Users/jo` to the
#   host while the k68 text check calls it another folder. The message names the path; the reason is not
#   pinned to a wording, only that it is not the generic "not an absolute Windows folder".
# - E: a UNC path is rejected with a message that says "UNC".
# - F: `~\x` is `~/x`; `~\a\b` is `~/a/b`.
# The pure function is checked here; the tools (start, scan) in tests/unit/test_windows_scan_k84.py.

@pytest.mark.parametrize("given", [
    "C:/Users/jo.", "C:/Users/jo ", r"C:\Users\jo.", "C:\\Users\\jo \\", "c:/users/jo./", "C:/Users/jo/proj.",
    "C:/Users/jo/proj /x", "C:/Users/jo..", "C:/Users/jo. .", "/c/Users/jo.", "/c/Users/jo ",
    "C:/Users/jo::$INDEX_ALLOCATION", "C:/Users/jo:stream", r"C:\Users\jo::$INDEX_ALLOCATION\proj",
    "C:/Users/jo/proj:x", "C:/Users/jo/.:x", "/c/Users/jo::$INDEX_ALLOCATION",
    "C:/Users/jo./..", "C:/Users/jo/x:/..",
], ids=lambda s: s)
def test_k84_a_component_ending_in_dot_or_space_or_holding_a_colon_is_rejected(given):
    from claude_code_sessions import paths

    with pytest.raises(ValueError) as caught:
        paths.norm_windows(given)
    text = str(caught.value)
    assert given in text or repr(given) in text, "the message must name the path: %r" % text
    assert "not an absolute Windows folder" not in text, "a wrong reason: %r" % text
    assert any(w in text.lower() for w in ("dot", "space", "colon", "stream", "':'", "trailing")), text


@pytest.mark.parametrize("given, want", [
    ("C:/Users/jo/.config", "C:/Users/jo/.config"),
    ("C:/Users/jo/a.b", "C:/Users/jo/a.b"),
    ("C:/Users/jo/..foo", "C:/Users/jo/..foo"),
    ("C:/Users/jo/.git/hooks", "C:/Users/jo/.git/hooks"),
    (r"C:\Program Files (x86)\My App", "C:/Program Files (x86)/My App"),
    ("C:/Users/John Doe/a b", "C:/Users/John Doe/a b"),
    ("C:/Users/jo/proj/./.", "C:/Users/jo/proj"),
    ("C:/Users/jo/proj/x/..", "C:/Users/jo/proj"),
    ("/c/Users/jo/.venv", "C:/Users/jo/.venv"),
    ("D:/", "D:/"),
    ("c:/", "C:/"),
])
def test_k84_ordinary_folders_still_pass(given, want):
    from claude_code_sessions import paths

    assert paths.norm_windows(given) == want


@pytest.mark.parametrize("given", [r"\\server\share\x", "//server/share/x", r"\\server\share", "//server/share",
                                   r"\\server\share\x" + "\\"])
def test_k84_a_unc_path_is_rejected_with_a_message_that_says_unc(given):
    from claude_code_sessions import paths

    with pytest.raises(ValueError) as caught:
        paths.norm_windows(given)
    assert "UNC" in str(caught.value), str(caught.value)


@pytest.mark.parametrize("given", [r"C:x", "dev", r"\Users\jo", "/srv/dev", ""])
def test_k84_other_rejections_do_not_claim_unc(given):
    from claude_code_sessions import paths

    with pytest.raises(ValueError) as caught:
        paths.norm_windows(given)
    assert "UNC" not in str(caught.value), str(caught.value)


@pytest.mark.parametrize("given, want", [
    ("~\\x", "~/x"), ("~\\dev\\proj", "~/dev/proj"), ("~\\dev/proj", "~/dev/proj"), ("~/x", "~/x"), ("~", "~"),
])
def test_k84_a_tilde_with_a_backslash_is_taken_like_a_slash(given, want):
    from claude_code_sessions import paths

    assert paths.norm_windows(given) == want


@pytest.mark.parametrize("given", ["~x", "~jo/x", "~~/x"])
def test_k84_a_tilde_that_is_no_home_prefix_is_still_rejected(given):
    from claude_code_sessions import paths

    with pytest.raises(ValueError):
        paths.norm_windows(given)


def test_k84_an_entry_with_a_backslash_tilde_path_is_stored_as_tilde_slash(tmp_path):
    from claude_code_sessions import registry

    path = tmp_path / "reg.yaml"
    registry.save_host(path, registry.Host(alias=HOST, search_roots=["~/dev"], commands=["claude"], os="windows",
                                           bash=r"C:\Program Files\Git\bin\bash.exe"))
    registry.save_entry(path, entry("~\\dev\\proj"))
    assert registry.load(path).entries["p"].path == "~/dev/proj"


@pytest.mark.parametrize("path", ["C:/Users/jo.", "C:/Users/jo ", "C:/Users/jo::$INDEX_ALLOCATION"])
def test_k84_an_entry_for_a_folder_win32_would_trim_is_rejected_and_not_written(tmp_path, path):
    from claude_code_sessions import registry

    reg = tmp_path / "reg.yaml"
    registry.save_host(reg, registry.Host(alias=HOST, search_roots=["~/dev"], commands=["claude"], os="windows",
                                          bash=r"C:\Program Files\Git\bin\bash.exe"))
    before = reg.read_text(encoding="utf-8")
    with pytest.raises(registry.RegistryError):
        registry.save_entry(reg, entry(path))
    assert reg.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("cwd", ["C:/Users/jo/proj.", "C:/Users/jo/proj ", r"C:\Users\jo\proj::$INDEX_ALLOCATION"])
def test_k84_a_reported_cwd_the_text_rule_rejects_matches_nothing_and_does_not_raise(cwd):
    from claude_code_sessions import sessions

    assert sessions.sessions_for(entry("C:/Users/jo/proj"), listed(cwd)) == []


@pytest.mark.parametrize("cwd", [r"C:\Users\jo\.config", r"c:\Users\jo\proj.v2", "C:/Users/jo/proj/"])
def test_k84_an_ordinary_cwd_does_not_start_raising(cwd):
    from claude_code_sessions import sessions

    want = "C:/Users/jo/" + ("proj.v2" if "v2" in cwd else ".config" if "config" in cwd else "proj")
    assert [s.cwd for s in sessions.sessions_for(entry(want), listed(cwd))] == [cwd]


# --- k148: a .mcp.json in a parent folder, C:/... up to the drive root --------------------------


def win_claude(box, tmp_path, monkeypatch):
    """The fake `claude` of test_claude_config on the Windows host's login PATH."""
    from test_claude_config import FAKE_CLAUDE, PARENT_MCP_LIST

    bindir = tmp_path / "bin"
    bindir.mkdir()
    write_script(bindir / "claude", FAKE_CLAUDE)
    write_lf(box / ".bash_profile", profile_path_line(bindir))
    (tmp_path / "mcp-list.txt").write_text(PARENT_MCP_LIST, encoding="utf-8")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "claude.log"))
    monkeypatch.setenv("FAKE_CLAUDE_MCP_LIST", str(tmp_path / "mcp-list.txt"))
    monkeypatch.delenv("FAKE_CLAUDE_MODE", raising=False)
    (box / "C:" / "Users" / "jo" / "dev" / "proj").mkdir(parents=True)


@colon_names()
@pytest.mark.parametrize("where", ["C:/Users/jo/dev", "C:/Users/jo", "C:"],
                         ids=["parent", "home", "drive_root"])
def test_k148_windows_finds_a_mcp_json_in_a_parent_up_to_the_drive_root(remote, box, tmp_path, monkeypatch, where):
    from claude_code_sessions import claude_config

    win_claude(box, tmp_path, monkeypatch)
    (box / where / ".mcp.json").write_text("{}", encoding="utf-8")

    found = claude_config.pending_mcp_servers(remote, "C:/Users/jo/dev/proj")

    assert found == ["hccs-grand", "hccs-mid"]
    [call] = [json.loads(line) for line in (tmp_path / "claude.log").read_text().splitlines()]
    assert call["cwd"].endswith("/C:/Users/jo/dev/proj"), call


@colon_names()
@pytest.mark.parametrize("folder", ["C:/Users/jo/dev/proj", "C:/", "C:/Users/jo/nowhere"],
                         ids=["folder", "drive_root", "missing_folder"])
def test_k148_windows_search_without_a_mcp_json_ends_and_does_not_run_claude(remote, box, tmp_path, monkeypatch,
                                                                             folder):
    """A walk over `C:/...` as text must end at the drive (`dirname C:` is `.`, `dirname .` is `.`)."""
    from claude_code_sessions import claude_config

    win_claude(box, tmp_path, monkeypatch)

    assert claude_config.pending_mcp_servers(remote, folder) == []

    assert not (tmp_path / "claude.log").exists()

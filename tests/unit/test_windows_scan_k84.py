"""k84 (step 1, red): scan dedupe without regard to case, UNC and `~\\x` roots and entries, and the k68
home check against folders Win32 would trim, on a Windows host. Not exercised on Windows.

The Windows host is the fake of tests/fake_ssh_windows with a throwaway HOME (as tests/unit/test_windows_paths.py:
`gitbash` stands for Git-Bash and spells the home `/c/Users/jo`; a folder literally named `C:` in the throwaway
home stands for the drive). The fake file system here is case-sensitive, so "the same folder in two cases" is
played by two directories that differ in case only (`C:/Src/proj` and `C:/src/proj`); on Windows they are one.

Decisions of the test writer (card k84 (a), [Vorschlag, k39]; the worker takes them):
- D: on a Windows host `discovery.scan_projects` lists each folder once, whatever the case of its path; which
  spelling is kept is not pinned (the first found is the natural one). A posix host stays case-sensitive.
- E: the scan answer of the tool (`claude_hosts scan`) carries `skipped_roots: [{"root": <as configured>,
  "reason": <text naming UNC>}]` for a UNC search root; the answer has no notes field that fits (`hint` is only
  there past 25 suggestions, `warning` and `scan_error` belong to add), so this is a new key. Without such a
  root the key is absent or empty. The other roots are still scanned. A UNC entry path (`start` with host +
  path) is rejected with a message that says UNC, before the host is asked.
- B at the tool: `start` in `C:/Users/jo.`, `C:/Users/jo ` or `C:/Users/jo::$INDEX_ALLOCATION` is rejected
  before the host is asked (no ssh call), so the k68 home/parent check is not bypassed.
- F: a scan root `~\\dev` is `~/dev`; so is the path of a start.
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from fakes import FAKE_SSH_WINDOWS_WORDS, FAKE_SSH_WORDS, colon_names, msys_path, write_script

TESTS = Path(__file__).resolve().parent.parent
HOST = "win1"
GIT_BASH_PATH = r"C:\Program Files\Git\bin\bash.exe"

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
    return home


@pytest.fixture
def remote(box, tmp_path):
    from claude_code_sessions.remote import Remote

    return Remote(host=HOST, ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash=str(tmp_path / "gitbash"))


def project(root, name, text="# Projekt\n"):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "CLAUDE.md").write_text(text, encoding="utf-8")


def paths_of(found):
    return sorted(c.path for c in found)


def folded(found):
    return sorted(c.path.casefold() for c in found)


# --- D: scan results are one per folder, case aside, on a Windows host --------------------------


@colon_names()
def test_k84_two_roots_that_differ_in_case_list_a_folder_once(remote, box):
    from claude_code_sessions import discovery

    project(box / "C:" / "Src", "proj")
    project(box / "C:" / "src", "proj")
    found = discovery.scan_projects(remote, ["C:/Src", "c:/src"])
    assert folded(found) == ["c:/src/proj"], paths_of(found)


@colon_names()
def test_k84_a_tilde_root_and_its_drive_spelling_list_a_folder_once(remote, box):
    from claude_code_sessions import discovery

    project(box / "dev", "alpha")
    project(box / "C:" / "users" / "jo" / "dev", "alpha")   # `C:/users/jo/dev`: the same folder in Windows
    found = discovery.scan_projects(remote, ["~/dev", "C:/users/jo/dev"])
    assert folded(found) == ["c:/users/jo/dev/alpha"], paths_of(found)


@colon_names()
def test_k84_a_folder_found_twice_in_different_case_inside_one_root_is_listed_once(remote, box):
    from claude_code_sessions import discovery

    project(box / "C:" / "src", "Proj")
    project(box / "C:" / "src", "proj")
    found = discovery.scan_projects(remote, ["C:/src"])
    assert folded(found) == ["c:/src/proj"], paths_of(found)


@colon_names()
def test_k84_different_folders_are_still_different_on_a_windows_host(remote, box):
    from claude_code_sessions import discovery

    project(box / "C:" / "src", "proj")
    project(box / "C:" / "src", "proj2")
    project(box / "C:" / "other", "proj")
    found = discovery.scan_projects(remote, ["C:/src", "C:/other"])
    assert paths_of(found) == ["C:/other/proj", "C:/src/proj", "C:/src/proj2"]


@colon_names()
def test_k84_the_kept_candidate_still_carries_its_claude_md_head(remote, box):
    from claude_code_sessions import discovery

    project(box / "C:" / "Src", "proj", "# Gross\n")
    project(box / "C:" / "src", "proj", "# Gross\n")
    [one] = discovery.scan_projects(remote, ["C:/Src", "C:/src"])
    assert one.claude_md_head == "# Gross\n"


@pytest.mark.skipif(sys.platform != "linux", reason="the posix check needs a case-sensitive file system")
def test_k84_a_posix_host_stays_case_sensitive(box):
    from claude_code_sessions import discovery
    from claude_code_sessions.remote import Remote

    posix = Remote(host="box1", ssh=FAKE_SSH_WORDS)
    project(box / "Src", "proj")
    project(box / "src", "proj")
    found = discovery.scan_projects(posix, ["~/Src", "~/src"])
    assert len(found) == 2, [c.path for c in found]
    assert sorted(c.path.rsplit("/", 2)[-2] for c in found) == ["Src", "src"]


# --- F: ~\x as a scan root ---------------------------------------------------------------------


@pytest.mark.parametrize("root", [r"~\dev", "~\\dev\\", r"~\dev\sub"])
def test_k84_a_backslash_tilde_scan_root_is_taken_like_a_slash_tilde_root(remote, box, root):
    from claude_code_sessions import discovery

    project(box / "dev", "alpha")
    project(box / "dev" / "sub", "deep")
    want = discovery.scan_projects(remote, [root.replace("\\", "/")])
    assert want, "the slash spelling finds nothing; the test is broken"
    assert paths_of(discovery.scan_projects(remote, [root])) == paths_of(want)


# --- E and B at the tools ----------------------------------------------------------------------


@pytest.fixture
def tools_on_windows(remote, box, tmp_path):
    from claude_code_sessions import registry, tools

    reg = tmp_path / "claude-code-sessions.yaml"
    reg.write_text("hosts: {}\nentries: {}\n", encoding="utf-8")

    def configure(roots):
        registry.save_host(reg, registry.Host(alias=HOST, search_roots=roots, commands=["claude"], os="windows",
                                              bash=remote.bash))

    deps = tools.Deps(hermes=SimpleNamespace(), registry_path=reg, remote=lambda alias: remote)
    return SimpleNamespace(deps=deps, configure=configure, reg=reg, tools=tools)


def call(env, tool, **args):
    return json.loads(getattr(env.tools, tool)(args, env.deps, session_id="sid-k84"))


def ssh_calls(tmp_path):
    log = tmp_path / "ssh.log"
    return log.read_text().splitlines() if log.exists() else []


@pytest.mark.parametrize("unc", [r"\\server\share\dev", "//server/share/dev", r"\\server\share"])
def test_k84_a_unc_search_root_is_reported_with_its_reason_and_the_others_are_scanned(tools_on_windows, box, unc):
    project(box / "dev", "alpha")
    tools_on_windows.configure([unc, "~/dev"])
    out = call(tools_on_windows, "claude_hosts", action="scan", host=HOST)
    assert out["status"] == "ok", out
    assert [s["path"] for s in out["suggestions"]] == ["C:/Users/jo/dev/alpha"], out
    skipped = out.get("skipped_roots")
    assert isinstance(skipped, list) and len(skipped) == 1, out
    assert skipped[0]["root"] == unc
    assert "UNC" in skipped[0]["reason"], skipped


def test_k84_a_scan_without_a_unc_root_reports_no_skipped_roots(tools_on_windows, box):
    project(box / "dev", "alpha")
    tools_on_windows.configure(["~/dev"])
    out = call(tools_on_windows, "claude_hosts", action="scan", host=HOST)
    assert out["status"] == "ok" and len(out["suggestions"]) == 1, out
    assert not out.get("skipped_roots"), out


@colon_names()
def test_k84_a_scan_of_the_tool_lists_a_folder_once_whatever_the_case_of_the_roots(tools_on_windows, box):
    project(box / "C:" / "Src", "proj")
    project(box / "C:" / "src", "proj")
    tools_on_windows.configure(["C:/Src", "c:/src"])
    out = call(tools_on_windows, "claude_hosts", action="scan", host=HOST)
    assert out["status"] == "ok", out
    assert out["total"] == 1 and len(out["suggestions"]) == 1, out


@pytest.mark.parametrize("unc", [r"\\server\share\x", "//server/share/x"])
def test_k84_a_start_in_a_unc_folder_is_rejected_naming_unc_before_the_host_is_asked(tools_on_windows, tmp_path, unc):
    tools_on_windows.configure(["~/dev"])
    out = call(tools_on_windows, "claude_sessions", action="start", host=HOST, path=unc, prompt="los")
    assert out["status"] == "rejected", out
    assert "UNC" in out["error"], out
    assert ssh_calls(tmp_path) == []


@pytest.mark.parametrize("folder", ["C:/Users/jo.", "C:/Users/jo ", r"C:\Users\jo.\proj", "C:/Users/jo::$INDEX_ALLOCATION",
                                    "C:/Users/jo/proj."])
def test_k84_a_start_in_a_folder_win32_would_trim_is_rejected_before_the_host_is_asked(tools_on_windows, tmp_path, folder):
    tools_on_windows.configure(["~/dev"])
    out = call(tools_on_windows, "claude_sessions", action="start", host=HOST, path=folder, prompt="los")
    assert out["status"] == "rejected", out
    assert ssh_calls(tmp_path) == [], "the host was asked before the path was refused"


def test_k84_an_entry_with_a_unc_path_is_rejected_by_the_registry_naming_unc(tools_on_windows):
    from claude_code_sessions import registry

    tools_on_windows.configure(["~/dev"])
    before = tools_on_windows.reg.read_text(encoding="utf-8")
    for path in (r"\\server\share\x", "//server/share/x"):
        with pytest.raises(registry.RegistryError) as caught:
            registry.save_entry(tools_on_windows.reg, registry.Entry(name="u", host=HOST, path=path, description="d"))
        assert "UNC" in str(caught.value), str(caught.value)
    assert tools_on_windows.reg.read_text(encoding="utf-8") == before

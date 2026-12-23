"""k76: `claude_hosts add` finds out whether a host is Windows (docs/architecture.md 7.2 point 1).
Not exercised on Windows: the shells' answers are played by tests/fake_ssh_windows.

Names fixed by these tests (the worker takes them):
- `discovery.detect_os(remote) -> discovery.HostOs(os, bash)`; `os` is "posix" or "windows",
  `bash` the Git-Bash path (None for posix). Whatever os the given Remote has, the probe is sent
  as a plain command.
- `discovery.PROBE_COMMAND`: the probe, one ssh command. Claim of these tests: on a posix host it
  succeeds and prints something that is not MINGW/MSYS/CYGWIN; under Git-Bash it prints MINGW...
  (`uname -s`); under cmd.exe and PowerShell it is no program and fails (rc 1). So the whole text is
  harmless in all three shells. The only other command detect_os may send is `remote.WINDOWS_COMMAND`.
- Windows: Git for Windows is found with `reg query` through the bootstrap (program `reg`/`reg.exe`,
  args `query <HKLM|HKCU>\\SOFTWARE\\GitForWindows /v InstallPath`), HKLM first, then HKCU; the path
  is `<InstallPath>\\bin\\bash.exe`.
- None found: `discovery.GitForWindowsMissing` (an Exception; its text names "Git for Windows").
- ssh failures (auth, unreachable, timeout) stay `remote.RemoteError`.
"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

from fakes import FAKE_SSH_WINDOWS_WORDS, ssh_words, write_script

TESTS = Path(__file__).resolve().parent.parent
GIT = r"C:\Program Files\Git"
BASH = GIT + r"\bin\bash.exe"
SHELLS = ["cmd", "powershell", "gitbash"]


def mods():
    from claude_code_sessions import discovery, remote

    return discovery, remote


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for var in ("FAKE_SSH_MODE", "FAKE_SSH_COLLAPSE", "FAKE_GIT_HKLM", "FAKE_GIT_HKCU", "FAKE_GIT_WOW",
                "FAKE_GIT_HKLM_TYPE", "FAKE_GIT_HKCU_TYPE", "FAKE_GIT_WOW_TYPE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.setenv("FAKE_SSH_HEADERS", str(tmp_path / "headers.log"))


class Files:
    """The seam of k80 (see the end of this file): what `discovery.bash_exists(windows, path)` answers.
    `present` None: every path exists (the k76 tests above); else only the paths in it."""

    def __init__(self):
        self.present = None
        self.asked = []
        self.remotes = []

    def __call__(self, remote, path):
        self.asked.append(path)
        self.remotes.append(remote)
        return self.present is None or path in self.present


@pytest.fixture(autouse=True)
def files(monkeypatch):
    seen = Files()
    # raising=False: before k80 the function does not exist yet, and the k76 tests must stay green.
    monkeypatch.setattr(mods()[0], "bash_exists", seen, raising=False)
    return seen


def probe_remote(**kw):
    return mods()[1].Remote(host="win1", ssh=FAKE_SSH_WINDOWS_WORDS, **kw)


def sent_commands(tmp_path):
    out = []
    for line in (tmp_path / "ssh.log").read_text().splitlines():
        words = json.loads(line)
        out.append(" ".join(words[words.index("--") + 1:]))
    return out


def test_the_probe_is_harmless_in_sh_cmd_and_powershell():
    discovery, _ = mods()
    probe = discovery.PROBE_COMMAND
    assert isinstance(probe, str) and probe.strip()
    # no metacharacter of any of the three shells: & | % ; ` quotes $ ^ \ < > ( ) { } # ! newline
    assert re.fullmatch(r"[A-Za-z0-9 ._=+/-]+", probe), probe
    for ch in "&|%;`'\"$^\\<>(){}#!\n":
        assert ch not in probe


def test_linux_host_is_posix_with_one_plain_probe(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_WIN_SHELL", "linux")
    discovery, _ = mods()
    info = discovery.detect_os(probe_remote())
    assert (info.os, info.bash) == ("posix", None)
    assert sent_commands(tmp_path) == [discovery.PROBE_COMMAND]


def test_the_fake_linux_host_is_linux_whatever_this_machines_uname_says(monkeypatch, tmp_path):
    # on a Windows test machine the fake's shell is Git-Bash, whose uname says MINGW (k127)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    write_script(bindir / "uname", "#!/bin/sh\necho MINGW64_NT-10.0-26200\n")
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_WIN_SHELL", "linux")
    discovery, _ = mods()

    assert discovery.detect_os(probe_remote()).os == "posix"


@pytest.mark.parametrize("shell", SHELLS)
def test_windows_host_is_found_with_the_git_bash_path(monkeypatch, tmp_path, shell):
    monkeypatch.setenv("FAKE_WIN_SHELL", shell)
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    discovery, remote = mods()
    info = discovery.detect_os(probe_remote())
    assert (info.os, info.bash) == ("windows", BASH)
    assert set(sent_commands(tmp_path)) <= {discovery.PROBE_COMMAND, remote.WINDOWS_COMMAND}
    assert sent_commands(tmp_path)[0] == discovery.PROBE_COMMAND  # nothing Windows-only before the probe said so


def test_hklm_wins_hkcu_is_the_fallback_and_a_trailing_backslash_is_dropped(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    discovery, _ = mods()
    monkeypatch.setenv("FAKE_GIT_HKCU", r"C:\Users\agent\AppData\Local\Programs\Git" + "\\")
    assert discovery.detect_os(probe_remote()).bash == r"C:\Users\agent\AppData\Local\Programs\Git\bin\bash.exe"
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    assert discovery.detect_os(probe_remote()).bash == BASH


def test_a_windows_remote_is_probed_plainly_too(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_WIN_SHELL", "powershell")
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    discovery, _ = mods()
    info = discovery.detect_os(probe_remote(os="windows", bash="/bin/bash"))
    assert (info.os, info.bash) == ("windows", BASH)
    assert sent_commands(tmp_path)[0] == discovery.PROBE_COMMAND


@pytest.mark.parametrize("shell", SHELLS)
def test_windows_without_git_for_windows_is_a_clear_error(monkeypatch, shell):
    monkeypatch.setenv("FAKE_WIN_SHELL", shell)
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing, match="Git for Windows"):
        discovery.detect_os(probe_remote())


def test_ssh_failures_are_remote_errors_not_a_verdict(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_SSH_MODE", "auth")
    discovery, remote = mods()
    with pytest.raises(remote.RemoteError) as caught:
        discovery.detect_os(probe_remote())
    assert caught.value.reason == "auth"


# --- k76 review round 1 (F4): odd InstallPath values ----------------------------------------


@pytest.mark.parametrize("shell", SHELLS)
def test_an_empty_install_path_is_git_for_windows_missing(monkeypatch, shell):
    # reg.exe can answer "InstallPath    REG_SZ    " with nothing after it; that is no Git.
    monkeypatch.setenv("FAKE_WIN_SHELL", shell)
    monkeypatch.setenv("FAKE_GIT_HKLM", "")
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing, match="Git for Windows"):
        discovery.detect_os(probe_remote())


def test_an_install_path_that_is_a_drive_root_joins_without_a_doubled_or_missing_backslash(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_HKLM", "C:\\")
    discovery, _ = mods()
    assert discovery.detect_os(probe_remote()).bash == "C:\\bin\\bash.exe"


# --- k76 step 6: REG_EXPAND_SZ is not expanded, it counts as no value ------------------------


def test_a_reg_expand_sz_install_path_is_git_for_windows_missing(monkeypatch):
    # %ProgramFiles%\Git would need the host's environment to expand; it must never be taken as a path.
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_HKLM", r"%ProgramFiles%\Git")
    monkeypatch.setenv("FAKE_GIT_HKLM_TYPE", "REG_EXPAND_SZ")
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing, match="Git for Windows"):
        discovery.detect_os(probe_remote())


def test_a_reg_expand_sz_under_hklm_does_not_hide_a_valid_reg_sz_under_hkcu(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_HKLM", r"%ProgramFiles%\Git")
    monkeypatch.setenv("FAKE_GIT_HKLM_TYPE", "REG_EXPAND_SZ")
    monkeypatch.setenv("FAKE_GIT_HKCU", r"C:\Users\agent\AppData\Local\Programs\Git")
    discovery, _ = mods()
    assert discovery.detect_os(probe_remote()).bash == r"C:\Users\agent\AppData\Local\Programs\Git\bin\bash.exe"


# --- k80 (docs/architecture.md 7.2 point 1, "Randfälle"): edge cases of the detection ---------
#
# THE SEAM the worker takes: `discovery.bash_exists(windows_remote, path) -> bool`, True when the
# file `path` (a Windows path, here `<InstallPath>\\bin\\bash.exe`) exists on the host. detect_os
# calls it as `discovery.bash_exists(...)` (looked up in the module, so the tests replace it there),
# with a Remote whose `os` is "windows", once per found path in key order, and stops at the first
# True. It goes through `run_native` (tests/unit/test_bash_exists.py), never through the bash under
# test. The tests here replace it by `Files` (above); the k76 tests above get "everything exists".

WOW_GIT = r"C:\Program Files (x86)\Git"
WOW_BASH = WOW_GIT + r"\bin\bash.exe"
USER_GIT = r"C:\Users\agent\AppData\Local\Programs\Git"
USER_BASH = USER_GIT + r"\bin\bash.exe"


def queried_keys(tmp_path):
    """The registry keys `reg query` was asked for, in order (decoded from the bootstrap headers)."""
    import sys

    sys.path.insert(0, str(TESTS))
    import winboot

    keys = []
    for line in (tmp_path / "headers.log").read_bytes().splitlines():
        exe, argstr, _, _ = winboot.decode_header(line)
        if exe.lower() in ("reg", "reg.exe"):
            keys.append(winboot.split_command_line(argstr)[1])
    return keys


@pytest.mark.parametrize("shell", ["busybox"])
def test_uname_windows_nt_counts_as_windows_and_the_registry_follows(monkeypatch, tmp_path, shell):
    monkeypatch.setenv("FAKE_WIN_SHELL", shell)
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    discovery, remote = mods()
    info = discovery.detect_os(probe_remote())
    assert (info.os, info.bash) == ("windows", BASH)
    assert sent_commands(tmp_path)[0] == discovery.PROBE_COMMAND
    assert queried_keys(tmp_path) == [r"HKLM\SOFTWARE\GitForWindows"]


def test_windows_nt_without_git_is_git_for_windows_missing_not_posix(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "busybox")
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing, match="Git for Windows"):
        discovery.detect_os(probe_remote())


def test_a_darwin_uname_stays_posix_and_asks_for_nothing_more(monkeypatch, tmp_path, files):
    # a posix shell prints Darwin; the host is no Windows host and no file is checked
    discovery, _ = mods()
    fake = tmp_path / "bin"
    fake.mkdir()
    ssh = fake / "ssh_darwin"
    write_script(ssh, "#!%s\nimport sys\nsys.stdout.write('Darwin\\n')\n" % sys.executable)
    info = discovery.detect_os(mods()[1].Remote(host="mac1", ssh=ssh_words(ssh)))
    assert (info.os, info.bash) == ("posix", None)
    assert files.asked == []


def test_linux_host_checks_no_file_and_reads_no_key(monkeypatch, tmp_path, files):
    monkeypatch.setenv("FAKE_WIN_SHELL", "linux")
    discovery, _ = mods()
    assert discovery.detect_os(probe_remote()).os == "posix"
    assert files.asked == []
    assert len(sent_commands(tmp_path)) == 1


def test_a_host_with_only_the_wow6432node_key_is_found(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_WOW", WOW_GIT)
    discovery, _ = mods()
    info = discovery.detect_os(probe_remote())
    assert (info.os, info.bash) == ("windows", WOW_BASH)


def test_the_keys_are_read_in_order_hklm_then_wow6432node_then_hkcu(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing):
        discovery.detect_os(probe_remote())  # no key at all: all three are asked, none skipped
    assert [k.upper() for k in queried_keys(tmp_path)] == [
        r"HKLM\SOFTWARE\GITFORWINDOWS",
        r"HKLM\SOFTWARE\WOW6432NODE\GITFORWINDOWS",
        r"HKCU\SOFTWARE\GITFORWINDOWS",
    ]


def test_hklm_beats_wow6432node_beats_hkcu(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    discovery, _ = mods()
    monkeypatch.setenv("FAKE_GIT_HKCU", USER_GIT)
    assert discovery.detect_os(probe_remote()).bash == USER_BASH
    monkeypatch.setenv("FAKE_GIT_WOW", WOW_GIT)
    assert discovery.detect_os(probe_remote()).bash == WOW_BASH
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    assert discovery.detect_os(probe_remote()).bash == BASH


def test_a_reg_expand_sz_under_wow6432node_counts_as_no_value(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_WOW", r"%ProgramFiles(x86)%\Git")
    monkeypatch.setenv("FAKE_GIT_WOW_TYPE", "REG_EXPAND_SZ")
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing, match="Git for Windows"):
        discovery.detect_os(probe_remote())


def test_a_reg_expand_sz_under_wow6432node_does_not_hide_a_valid_hkcu(monkeypatch):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_WOW", r"%ProgramFiles(x86)%\Git")
    monkeypatch.setenv("FAKE_GIT_WOW_TYPE", "REG_EXPAND_SZ")
    monkeypatch.setenv("FAKE_GIT_HKCU", USER_GIT)
    discovery, _ = mods()
    assert discovery.detect_os(probe_remote()).bash == USER_BASH


def test_the_found_path_is_checked_on_the_windows_host_before_it_is_taken(monkeypatch, files):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    discovery, _ = mods()
    assert discovery.detect_os(probe_remote()).bash == BASH
    assert files.asked == [BASH]
    assert [r.os for r in files.remotes] == ["windows"]


def test_a_key_whose_file_is_missing_is_skipped_for_a_later_key_that_exists(monkeypatch, files):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    monkeypatch.setenv("FAKE_GIT_WOW", WOW_GIT)
    monkeypatch.setenv("FAKE_GIT_HKCU", USER_GIT)
    files.present = {USER_BASH}
    discovery, _ = mods()
    assert discovery.detect_os(probe_remote()).bash == USER_BASH
    assert files.asked == [BASH, WOW_BASH, USER_BASH]


def test_the_first_key_whose_file_exists_wins_and_later_ones_are_not_checked(monkeypatch, files):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    monkeypatch.setenv("FAKE_GIT_WOW", WOW_GIT)
    monkeypatch.setenv("FAKE_GIT_HKCU", USER_GIT)
    files.present = {WOW_BASH, USER_BASH}
    discovery, _ = mods()
    assert discovery.detect_os(probe_remote()).bash == WOW_BASH
    assert files.asked == [BASH, WOW_BASH]


def test_keys_found_but_no_file_names_every_checked_path(monkeypatch, files):
    monkeypatch.setenv("FAKE_WIN_SHELL", "powershell")
    monkeypatch.setenv("FAKE_GIT_HKLM", GIT)
    monkeypatch.setenv("FAKE_GIT_HKCU", USER_GIT)
    files.present = set()
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing) as caught:
        discovery.detect_os(probe_remote())
    text = str(caught.value)
    assert BASH in text and USER_BASH in text
    assert "bash.exe" in text and "win1" in text
    assert files.asked == [BASH, USER_BASH]


def test_a_single_key_without_its_file_names_that_path(monkeypatch, files):
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_GIT_WOW", WOW_GIT)
    files.present = set()
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing, match=re.escape(WOW_BASH)):
        discovery.detect_os(probe_remote())


@pytest.mark.parametrize("shell", SHELLS)
def test_no_key_at_all_says_where_was_looked_what_is_not_searched_and_the_way_out(monkeypatch, shell):
    monkeypatch.setenv("FAKE_WIN_SHELL", shell)
    discovery, _ = mods()
    with pytest.raises(discovery.GitForWindowsMissing) as caught:
        discovery.detect_os(probe_remote())
    text = str(caught.value)
    low = text.lower()
    assert "Git for Windows" in text
    assert "WOW6432Node" in text                    # among the places looked
    assert "scoop" in low and "portabl" in low      # named as not searched (portable / portables)
    assert "installer" in text                      # the way out: Git for Windows with its installer
    for setting in ("config", "ssh_command", "bash_path"):
        assert setting not in low, "the message must offer no setting: %r" % setting

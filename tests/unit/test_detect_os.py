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
import re
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent.parent
FAKE_SSH = str(TESTS / "fake_ssh_windows")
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
    for var in ("FAKE_SSH_MODE", "FAKE_SSH_COLLAPSE", "FAKE_GIT_HKLM", "FAKE_GIT_HKCU",
                "FAKE_GIT_HKLM_TYPE", "FAKE_GIT_HKCU_TYPE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.setenv("FAKE_SSH_HEADERS", str(tmp_path / "headers.log"))


def probe_remote(**kw):
    return mods()[1].Remote(host="win1", ssh=(FAKE_SSH,), **kw)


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

"""k85 (step 1, red): claude.exe from the native installer is the requirement on a Windows host.
Not exercised on Windows.

The claim (card k85, [Vorschlag, k39]): `claude_hosts add` (confirmed) on a Windows host where Git-Bash finds
`claude` only as npm's shims (`claude` sh script, `claude.cmd`, `claude.ps1`; no `claude.exe` on the PATH)
answers `status: error`, saves nothing, and the message names `claude.exe` from the native installer and says
that the npm install (`claude.cmd`) cannot be started (a session start runs claude natively, k77; `.cmd` would
need cmd.exe, which reads `& | ^ %VAR%` in the prompt). A Windows host with `claude.exe` is accepted as today,
also with the npm shims beside it. A posix host is not asked about `claude.exe` at all.

Seam of the test writer's choice (the worker builds to it):
- The tool is called end to end: `tools.claude_hosts(args, deps, session_id)` with the confirm gate
  (confirm_needed, `confirm_gate.pre_tool_call`, then the confirming call), over the fake of
  tests/fake_ssh_windows with a throwaway HOME. `discovery.detect_os` is replaced by a function that answers
  `HostOs("windows", <a script standing for Git-Bash>)` (its own tests: tests/unit/test_detect_os.py).
- What the host has is a directory of executable files on the PATH of Git-Bash (the login profile of the throwaway
  HOME) and of the native programs: npm shims = `claude`, `claude.cmd`, `claude.ps1`; the native installer =
  `claude.exe`, and `claude` beside it (what MSYS makes of `claude.exe` when it resolves the bare name: Linux
  has no such rule, so the file stands in for it). `claude.cmd` and `claude.ps1` may lie beside either.
- So the answer depends only on whether a file `claude.exe` is on the PATH, and the worker may look for it by
  any means a Git-Bash script has (`command -v claude.exe` and the like). Nothing here pins which command
  or which module (`discovery.discover_commands` or the tool) asks.
- The error text is English like the neighbouring "Claude Code is missing on ..."; only `claude.exe`, `claude.cmd`,
  `npm` and "native" (installer) are looked for, case-blind.
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from fakes import (FAKE_SSH_WINDOWS_WORDS, FAKE_SSH_WORDS, msys_path, only_the_tests_claude_line, profile_path_line,
                   write_lf, write_script)

TESTS = Path(__file__).resolve().parent.parent
HOST = "win1"

GITBASH = """#!/bin/bash
# stands for Git-Bash: /bin/bash, and the throwaway home spelled the way Git-Bash spells the profile
set -o pipefail
repl=$(printf '%s' "$FAKE_WIN_HOME" | sed 's/[\\\\&#]/\\\\&/g')
/bin/bash "$@" | sed -z "s#$FAKE_REAL_HOME#$repl#g"
"""

FAKE_CLAUDE = """#!/bin/sh
case "$1" in
  -p) cat >/dev/null; echo OK ;;
  agents) echo '[]' ;;
esac
exit 0
"""
SHIM = "#!/bin/sh\necho shim\n"


def _exec(path: Path, text: str) -> None:
    write_script(path, text)


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A throwaway Windows host: HOME, a Git-Bash stand-in and an empty directory on its PATH."""
    from claude_code_sessions import discovery

    home = tmp_path / "home"
    home.mkdir()
    gitbash = tmp_path / "gitbash"
    _exec(gitbash, GITBASH)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FAKE_REAL_HOME", msys_path(home))
    monkeypatch.setenv("FAKE_WIN_HOME", "/c/Users/jo")
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    for var in ("FAKE_SSH_MODE", "FAKE_SSH_COLLAPSE", "FAKE_GIT_HKLM", "FAKE_GIT_HKCU"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    write_lf(home / ".bash_profile", only_the_tests_claude_line() + profile_path_line(bindir))
    state = SimpleNamespace(bindir=bindir, home=home, gitbash=str(gitbash), os="windows")
    monkeypatch.setattr(discovery, "detect_os", lambda remote: discovery.HostOs(
        state.os, state.gitbash if state.os == "windows" else None))
    return state


def npm_shims(host):
    _exec(host.bindir / "claude", FAKE_CLAUDE)   # the sh script npm writes for Git-Bash
    _exec(host.bindir / "claude.cmd", SHIM)
    _exec(host.bindir / "claude.ps1", SHIM)


def native_install(host):
    _exec(host.bindir / "claude.exe", FAKE_CLAUDE)
    if not (host.bindir / "claude").exists():
        _exec(host.bindir / "claude", FAKE_CLAUDE)   # what MSYS makes of the bare name claude


@pytest.fixture
def env(tmp_path, host):
    from claude_code_sessions import registry, tools
    from claude_code_sessions.remote import Remote

    reg = tmp_path / "claude-code-sessions.yaml"
    reg.write_text("hosts: {}\nentries: {}\n", encoding="utf-8")
    deps = tools.Deps(hermes=SimpleNamespace(), registry_path=reg,
                      remote=lambda alias: Remote(host=alias, ssh=FAKE_SSH_WINDOWS_WORDS if host.os == "windows" else FAKE_SSH_WORDS))
    return SimpleNamespace(deps=deps, reg=reg, tools=tools, registry=registry)


def add_host(env, alias=HOST):
    """The confirmed add, through the gate as Hermes runs it."""
    from claude_code_sessions import confirm_gate

    args = {"action": "add", "host": alias}
    first = json.loads(env.tools.claude_hosts(dict(args), env.deps, session_id="sid-k85"))
    assert first["status"] == "confirm_needed", first
    args["confirm"] = True
    verdict = confirm_gate.pre_tool_call(tool_name="claude_hosts", args=dict(args), session_id="sid-k85",
                                         tool_call_id="call_k85")
    assert verdict and verdict["action"] == "approve", verdict
    return json.loads(env.tools.claude_hosts(dict(args), env.deps, session_id="sid-k85"))


def test_k85_a_windows_host_with_only_the_npm_shims_is_refused_and_not_saved(env, host):
    npm_shims(host)
    before = env.reg.read_text(encoding="utf-8")
    out = add_host(env)
    assert out["status"] == "error", out
    assert HOST not in env.registry.load(env.reg).hosts
    assert env.reg.read_text(encoding="utf-8") == before


def test_k85_the_refusal_names_claude_exe_from_the_native_installer_and_says_npm_cannot_be_started(env, host):
    npm_shims(host)
    out = add_host(env)
    assert out["status"] == "error", out
    text = out["error"].lower()
    for word in ("claude.exe", "claude.cmd", "npm", "native"):
        assert word in text, "%r is missing from the refusal: %r" % (word, out["error"])


def test_k85_only_the_sh_script_and_the_cmd_shim_is_refused_too(env, host):
    _exec(host.bindir / "claude", FAKE_CLAUDE)
    _exec(host.bindir / "claude.cmd", SHIM)
    out = add_host(env)
    assert out["status"] == "error" and "claude.exe" in out["error"], out
    assert HOST not in env.registry.load(env.reg).hosts


def test_k85_a_windows_host_with_claude_exe_is_accepted_and_saved(env, host):
    native_install(host)
    out = add_host(env)
    assert out["status"] == "ok", out
    saved = env.registry.load(env.reg).hosts[HOST]
    assert saved.os == "windows" and "claude" in saved.commands


def test_k85_claude_exe_with_the_npm_shims_beside_it_is_accepted(env, host):
    npm_shims(host)
    native_install(host)
    out = add_host(env)
    assert out["status"] == "ok", out
    assert HOST in env.registry.load(env.reg).hosts


def test_k85_the_refused_host_is_accepted_once_claude_exe_is_there(env, host):
    npm_shims(host)
    assert add_host(env)["status"] == "error"
    native_install(host)
    assert add_host(env)["status"] == "ok"


def test_k85_a_posix_host_is_not_asked_for_claude_exe(env, host):
    host.os = "posix"
    _exec(host.bindir / "claude", FAKE_CLAUDE)    # no claude.exe, no claude.cmd: a Linux install
    out = add_host(env, "box1")
    assert out["status"] == "ok", out
    saved = env.registry.load(env.reg).hosts["box1"]
    assert saved.os == "posix" and saved.commands == ["claude"]


def test_k85_a_windows_host_without_any_claude_keeps_its_old_refusal(env, host):
    out = add_host(env)
    assert out["status"] == "error", out
    assert "Claude Code is missing" in out["error"], out
    assert HOST not in env.registry.load(env.reg).hosts

"""k43: `claude_hosts add` refuses a host whose login shell bends the command line.

Decision (card k43, docs/architecture.md 7 point 1, "Anmeldeshell"): after the OS probe, on a POSIX host
only, a fixed argument with a backslash pair, a single quote, `$`, `!`, a space and a newline is sent
through the normal path (`remote.run`: `bash -lc` plus shlex) and echoed back; a different echo means
the host is not added.

Names fixed by these tests (my shape, the worker takes them):
- `discovery.SHELL_PROBE`: the fixed argument, a str with all six features.
- `discovery.check_login_shell(remote) -> None`: one `remote.run(remote, ["printf", "%s", SHELL_PROBE])`
  and nothing else; `printf %s` echoes the argument byte for byte, no newline added.
- `discovery.LoginShellError(Exception)`: raised when the echo differs or the command fails (fish: echo
  bent; tcsh: exit 1) with `discovery.LOGIN_SHELL_MESSAGE` as its text, and on exit 127 (no bash) with
  `discovery.BASH_MISSING_MESSAGE % host`.
- LOGIN_SHELL_MESSAGE is exactly the text of the card; BASH_MISSING_MESSAGE is (my wording):
  "bash was not found on %s; every command runs there as bash -lc, so bash must be installed."
- ssh failures (exit 255) stay `remote.RemoteError`.

The host is played by a small ssh stand-in (see SSH_STUB); the live container run of the card (fish,
tcsh, busybox sh) is not repeated here. Not exercised on Windows.
"""
import json
import re
import shlex
import sys
from pathlib import Path

import pytest

from fakes import TESTS, ssh_words, write_script


HOST = "box1"
LOGIN_SHELL_MESSAGE = ("The login shell changes the command line (e.g. fish, tcsh); "
                       "set bash, zsh or sh for this user.")
BASH_MISSING_START = "bash was not found on box1"
MARKER = re.compile(r"hccs-[0-9a-f]{32}")

# What the user's login shell does to the command line `ssh host -- <command>` carries, by SHELLSIM:
#   ok      runs it as it is (bash, zsh, sh)
#   fish    runs it with every backslash pair collapsed to one (fish 4.0.2, observed)
#   tcsh    exit 1, "x: Event not found." (tcsh 6.24.13, observed)
#   nobash  exit 127, "sh: bash: not found" (busybox sh without bash, observed)
SSH_STUB = r'''#!%(py)s
import json, os, subprocess, sys
args = sys.argv[1:]
cmd = args[args.index("--") + 1] if "--" in args else args[-1]
with open(os.environ["STUB_LOG"], "a") as fh:
    fh.write(json.dumps(args) + "\n")
mode = os.environ.get("SHELLSIM", "ok")
if mode == "tcsh":
    sys.stderr.write("x: Event not found.\nUnmatched '\"'.\n")
    sys.exit(1)
if mode == "nobash":
    sys.stderr.write("sh: bash: not found\n")
    sys.exit(127)
if mode == "fish":
    cmd = cmd.replace("\\\\", "\\")
sys.path.insert(0, %(tests)r)
import fakes   # on Windows the command stays off bash's command line, where MSYS reads "\\" as one (k127)
env = dict(os.environ)
sys.exit(subprocess.run(fakes.shell_words(cmd, env), env=env).returncode)
'''


def disc():
    from claude_code_sessions import discovery

    return discovery


@pytest.fixture
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.delenv("SHELLSIM", raising=False)
    stub = tmp_path / "ssh_stub"
    write_script(stub, SSH_STUB % {"py": sys.executable, "tests": str(TESTS)})
    from claude_code_sessions.remote import Remote

    return Remote(host=HOST, ssh=ssh_words(stub)), tmp_path / "ssh.log"


def sent(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_probe_argument_has_all_six_features():
    probe = disc().SHELL_PROBE
    assert "\\\\" in probe, "a backslash pair"
    for feature, name in [("'", "single quote"), ("$", "dollar"), ("!", "exclamation mark"),
                          (" ", "space"), ("\n", "newline")]:
        assert feature in probe, name


def test_probe_goes_through_the_normal_command_builder(box):
    remote, log = box
    disc().check_login_shell(remote)
    [args] = sent(log)
    command = args[args.index("--") + 1]
    [marker] = set(MARKER.findall(command))
    from claude_code_sessions import remote as remote_mod

    expected = remote_mod._command_line(remote, ["printf", "%s", disc().SHELL_PROBE], None, marker)
    assert args == expected[len(remote.ssh):], "the probe must be what the normal builder makes of it, not a special command"
    assert command.startswith("bash -lc "), command
    assert shlex.split(command)[0:2] == ["bash", "-lc"]


def test_identical_echo_passes(box):
    remote, _log = box
    assert disc().check_login_shell(remote) is None


def test_a_fish_like_shell_that_collapses_the_backslash_pair_is_rejected(box, monkeypatch):
    remote, _log = box
    monkeypatch.setenv("SHELLSIM", "fish")
    with pytest.raises(disc().LoginShellError) as err:
        disc().check_login_shell(remote)
    assert LOGIN_SHELL_MESSAGE in str(err.value)


def test_a_tcsh_like_failure_is_rejected_with_the_same_text(box, monkeypatch):
    remote, _log = box
    monkeypatch.setenv("SHELLSIM", "tcsh")
    with pytest.raises(disc().LoginShellError) as err:
        disc().check_login_shell(remote)
    assert LOGIN_SHELL_MESSAGE in str(err.value)


def test_a_missing_bash_has_its_own_message(box, monkeypatch):
    remote, _log = box
    monkeypatch.setenv("SHELLSIM", "nobash")
    with pytest.raises(disc().LoginShellError) as err:
        disc().check_login_shell(remote)
    text = str(err.value)
    assert text.startswith(BASH_MISSING_START), text
    assert LOGIN_SHELL_MESSAGE not in text


def test_the_messages_are_the_constants():
    d = disc()
    assert d.LOGIN_SHELL_MESSAGE == LOGIN_SHELL_MESSAGE
    assert d.BASH_MISSING_MESSAGE % HOST == BASH_MISSING_START + (
        "; every command runs there as bash -lc, so bash must be installed.")

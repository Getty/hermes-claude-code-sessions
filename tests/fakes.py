"""The one place where the tests' fakes learn about the platform (card k107).

The tests run the plugin against stand-ins: `tests/fake_ssh` and `tests/fake_ssh_windows` for ssh, and
small scripts the tests write for `claude`, a Git-Bash, a messenger. All of them are scripts with a
shebang, and Windows cannot execute a shebang. So every test and every contract home takes the words
of its fake ssh from here, and writes its scripts through `write_script`; no test switches on the
platform itself.

* `ssh_words(script)`: `(sys.executable, <script>)` on Windows, `(<script>,)` elsewhere. `FAKE_SSH_WORDS`
  and `FAKE_SSH_WINDOWS_WORDS` are the two fakes; `FAKE_SSH` / `FAKE_SSH_WINDOWS` are their script paths
  (for a docstring or a test that wants the file itself).
* `ssh_command_setting(words)`: the YAML flow list for `ssh_command:` in a home's config.yaml.
* The fake remote side runs sh/bash. On Windows that must be the bash of Git for Windows: `git_bash()`
  finds it (env `HCCS_TEST_BASH` first, then the Git for Windows next to `git` on the PATH) and refuses
  the WSL launcher (`System32\\bash.exe`) and the Store stub. The fakes call it themselves. `stop_without_bash()`
  (called by tests/conftest.py at session start) ends a Windows run without it, with one message.
* `shell_words(command, env)`: on Windows the command travels in the environment, not on bash's command
  line: Git-Bash turns `\\\\` into `\\` when it reads its own Windows command line (k127).
* `bash_path(path)`: what the fake machine's Git-Bash calls a folder of the test machine (`%TEMP%` is
  mounted as `/tmp` there); what a test expects back from it, and what it gives a posix stand-in.
* `LINUX_UNAME`, `posix_pwd`: what makes the fake posix host on Git-Bash answer `uname` and `pwd -W` as one.
* `posix_only(reason)`: the one skip mark for tests that cannot hold on Windows, always with its reason.
* `write_script`, `write_lf`, `profile_path_line`, `msys_path`: files a shell reads are written with LF
  only (a `\\r` ends up in the shell's words), scripts get their interpreter in a form Git-Bash can start,
  and a directory is put on a login shell's PATH in the form Git-Bash reads.
* `hermes_python()`, `hermes_cwd()`, `link_package()`: how the contract tests start the pinned Hermes.
* `PLUGIN_ID`, `ROUTE_PREFIX`, `PLUGINS_ENABLED`, `PLUGINS_ENTRY`: the plugin's id (k129: `claude-code-sessions`,
  the manifest name Hermes keys the plugin on), the dashboard route prefix under it, and the two config.yaml
  fragments that enable it and open its `plugins.entries.<id>` block. The repo's package folder keeps its
  Python name `claude_code_sessions`, as does the toolset (`PACKAGE_NAME`).

The parts under `if _windows()` are run by the suite on a Windows 11 machine with Git for Windows
(card k127). What a stand-in cannot show is how Windows' own `ssh.exe` and a real sshd behave. Every platform decision reads `sys.platform`
at call time, so a test can play the other platform (tests/unit/test_fakes.py).
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
PLUGIN_ID = "claude-code-sessions"
PACKAGE_NAME = "claude_code_sessions"
ROUTE_PREFIX = "/api/plugins/" + PLUGIN_ID
PLUGINS_ENABLED = 'plugins:\n  enabled: ["%s"]\n' % PLUGIN_ID
PLUGINS_ENTRY = '  entries:\n    %s:\n' % PLUGIN_ID
FAKE_SSH = TESTS / "fake_ssh"
FAKE_SSH_WINDOWS = TESTS / "fake_ssh_windows"
NO_BASH_REASON = "needs Git for Windows bash for the fake remote"
# The one message a Windows run stops with when there is no bash (the guide quotes it).
NO_BASH_STOP = "tests need Git for Windows bash: install it or set HCCS_TEST_BASH to its bash.exe (not System32\\bash.exe, that is WSL)"

# What is never a bash for the fakes: the WSL launcher, the Store's app-execution alias.
_REFUSED_PARTS = ("\\windows\\system32\\", "\\windows\\sysnative\\", "\\windows\\syswow64\\", "\\windowsapps\\")


def _windows():
    return sys.platform == "win32"


def ssh_words(script):
    """The words that start the fake ssh `script`: an interpreter first on Windows, where a script
    with a shebang is not a program."""
    return (sys.executable, str(script)) if _windows() else (str(script),)


FAKE_SSH_WORDS = ssh_words(FAKE_SSH)
FAKE_SSH_WINDOWS_WORDS = ssh_words(FAKE_SSH_WINDOWS)


def ssh_command_setting(words):
    """`["a", "b"]` as a YAML flow list that survives backslashes: JSON is YAML's double-quoted style."""
    return json.dumps(list(words))


def _refused(path):
    low = str(path).replace("/", "\\").lower()
    return any(part in low for part in _REFUSED_PARTS) or low.endswith("\\wsl.exe")


def _bash_in(root):
    for rel in (("bin", "bash.exe"), ("usr", "bin", "bash.exe")):
        cand = Path(root, *rel)
        if cand.is_file() and not _refused(cand):
            return str(cand)
    return None


def git_bash():
    """The bash.exe of Git for Windows, or None (always None off Windows: the fakes use `sh`/`bash` of
    the PATH there). Order: env HCCS_TEST_BASH (taken as given if it is a file, refused if it is the
    WSL launcher), then the Git install next to `git` on the PATH: `<Git>\\cmd\\git.exe`,
    `<Git>\\bin\\git.exe` or `<Git>\\mingw64\\bin\\git.exe` -> `<Git>\\bin\\bash.exe`, then
    `<Git>\\usr\\bin\\bash.exe`."""
    if not _windows():
        return None
    given = os.environ.get("HCCS_TEST_BASH")
    if given:
        return given if os.path.isfile(given) and not _refused(given) else None
    git = shutil.which("git")
    if not git:
        return None
    here = Path(git).resolve().parent
    for root in (here.parent, here.parent.parent):
        found = _bash_in(root)
        if found:
            return found
    return None


def stop_without_bash():
    """Called at the start of the pytest session (tests/conftest.py): on Windows without Git for Windows
    bash the whole run stops at once with `NO_BASH_STOP` and exit code 2, instead of exit 127 in every
    fake-ssh test. Off Windows, or with a bash found, it does nothing."""
    import pytest

    if _windows() and git_bash() is None:
        pytest.exit(NO_BASH_STOP, returncode=2)


def posix_only(reason):
    """Skip mark for a test that cannot hold on Windows; `reason` says why, in the test's own terms."""
    import pytest

    return pytest.mark.skipif(sys.platform == "win32", reason="POSIX only: " + reason)


def colon_names():
    """Skip mark for a test whose fake Windows host keeps drive `C:` as a folder named `C:` in its
    throwaway home: no Windows file name holds a colon (WinError 123, "The filename, directory name,
    or volume label syntax is incorrect")."""
    return posix_only("the fake Windows host keeps drive C: as a folder named `C:`; a Windows file name has no colon")


_COMMAND_VARIABLE = "HCCS_FAKE_COMMAND"


def shell_words(command, env=None):
    """The words the fake remote runs a command string with: `sh -c` here, Git for Windows' bash there.
    With `env` (the environment the caller starts them with) Windows puts the command into it and keeps it
    off bash's command line, which MSYS would read by its own rules; stdin stays the program's."""
    if _windows():
        bash = git_bash()
        if bash is None:
            raise RuntimeError(NO_BASH_REASON)
        if env is None:
            return [bash, "-c", command]
        env[_COMMAND_VARIABLE] = command
        return [bash, "-c", 'c=$%s; unset %s; eval "$c"' % (_COMMAND_VARIABLE, _COMMAND_VARIABLE)]
    return ["sh", "-c", command]


# Exported to every bash below a fake posix host, for a Windows test machine: Git-Bash there says MINGW to
# `uname`, and the plugin would take the stand-in for a Windows host.
LINUX_UNAME = ("BASH_FUNC_uname%%", '() { case "$*" in ""|-s) echo Linux;; *) command uname "$@";; esac; }')


POSIX_PWD_FLAG = "HCCS_FAKE_POSIX_PWD"
# A plain dict for the child only: `os.environ` upper-cases names on Windows, and the function would be `PWD`.
POSIX_PWD = ("BASH_FUNC_pwd%%", '() { case "$*" in -W) return 1;; *) builtin pwd "$@";; esac; }')


def posix_pwd(monkeypatch):
    """For a test that gives the fake posix host posix paths (`bash_path`): its `pwd -W` fails as on a posix
    host. Git-Bash answers it with `C:/...`, the plugin asks that first, and every folder would seem to be a
    link to another one. Not for every test: the ones that write `C:\\...` keys need Git-Bash's answer."""
    monkeypatch.setenv(POSIX_PWD_FLAG, "1")


def bash_path(path):
    """`path` as the fake machine's shell names it: as it is off Windows and when it is already posix, else
    Git-Bash's `cygpath -u`, which knows the mounts (`%TEMP%` is `/tmp`, where `msys_path` would say
    `/c/...`)."""
    text = str(path)
    if not _windows() or text.startswith("/"):
        return text
    done = subprocess.run([git_bash(), "-c", 'cygpath -u -- "$HCCS_PATH"'], env=dict(os.environ, HCCS_PATH=text),
                          capture_output=True, text=True, encoding="utf-8", check=True)
    return done.stdout.rstrip("\n")


def sh_words():
    """The program words of a `sh` a test starts itself (the permission hook script): `sh`, or Git for
    Windows' bash there (a Windows run has that bash: `stop_without_bash`)."""
    return [git_bash() or "bash"] if _windows() else ["sh"]


def launch_words(exe):
    """How a fake Windows host starts the program `exe`: the recorded path of a script (a Git-Bash
    stand-in with a shebang) through Git for Windows' bash; the literal `/bin/bash` that the tests record
    as the Git-Bash path becomes that bash; anything else as it is. Off Windows: `[exe]`."""
    if not _windows():
        return [exe]
    bash = git_bash()
    if exe == "/bin/bash" and bash:
        return [bash]
    try:
        with open(exe, "rb") as fh:
            starts_script = fh.read(2) == b"#!"
    except OSError:
        starts_script = False
    if starts_script and bash:
        return [bash, exe]
    return [exe]


def msys_path(path):
    """`C:\\a\\b` as `/c/a/b`, the way Git-Bash reads a directory in a PATH; other paths as they are."""
    text = str(path)
    if _windows() and len(text) >= 2 and text[1] == ":":
        return "/" + text[0].lower() + text[2:].replace("\\", "/")
    return text


def profile_path_line(bindir):
    """The login-profile line that puts `bindir` first on a login shell's PATH."""
    return 'export PATH="%s:$PATH"\n' % msys_path(bindir)


def only_the_tests_claude_line():
    """The login-profile line that takes every folder with a `claude` or a `claude_with_*` off the PATH.
    Git-Bash's login shell keeps the PATH of the Windows machine, so an installed Claude Code would be
    part of the fake machine (k127); a test adds its own programs after this line."""
    return ('p=; o=$IFS; IFS=:; for d in $PATH; do c=; for f in "$d"/claude "$d"/claude.exe "$d"/claude_with_*; do '
            '[ -e "$f" ] && c=1; done; [ "$c" ] || p="$p${p:+:}$d"; done; IFS=$o; PATH=$p\n')


def write_lf(path, text):
    """Write `text` with LF line ends whatever the platform: shells and byte-compared files read LF."""
    path = Path(path)
    path.write_bytes(text.encode("utf-8"))
    return path


def _script_text(text):
    """On Windows the shebang names an interpreter Git-Bash can start: the running python for
    `env python3`, a drive path in its `/c/...` form."""
    if not _windows():
        return text
    first, sep, rest = text.partition("\n")
    words = first[2:].split() if first.startswith("#!") else []
    if words and words[-1] in ("python3", "python") and words[0].endswith("env"):
        first = "#!" + msys_path(sys.executable)
    elif words and len(words[0]) > 1 and words[0][1] == ":":
        first = "#!" + msys_path(words[0]) + "".join(" " + w for w in words[1:])
    return first + sep + rest


def write_script(path, text):
    """Write a fake program: LF only, executable, its interpreter startable on this platform."""
    path = write_lf(path, _script_text(text))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ---- the contract tests: the pinned Hermes ----------------------------------------------------------


def new_test_home(dev, prefix):
    """A new throwaway HERMES_HOME under `<dev>/test-homes/`, the parents made: a fresh clone that was
    never set up by `make` has no `.dev` (k127)."""
    homes = Path(dev) / "test-homes"
    homes.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=homes))


def hermes_python():
    """The interpreter of the pinned Hermes for a probe. Off Windows: `.dev/venv/bin/python`, exactly as
    `make dev-env` makes it (a missing one stays a failure of the test, as before). On Windows: the
    `.dev/venv` of the repo if it has one (`Scripts\\python.exe`), else `sys.executable`, which a run with
    Hermes through PYTHONPATH inherits."""
    dev = REPO / ".dev" / "venv"
    if not _windows():
        return dev / "bin" / "python"
    own = dev / "Scripts" / "python.exe"
    return own if own.exists() else Path(sys.executable)


def hermes_missing_reason():
    """None if a probe can start, else why not (the contract tests fail with it)."""
    py = hermes_python()
    if _windows() and py == Path(sys.executable):
        return None
    if not py.exists():
        return "pinned Hermes venv missing: run `make dev-env` (%s)" % py
    return None


def hermes_cwd():
    """The folder a probe starts in: the Hermes checkout of `make dev-env`, or the repo where Hermes
    comes through PYTHONPATH (Windows only)."""
    checkout = REPO / ".dev" / "hermes-agent"
    return checkout if checkout.exists() or not _windows() else REPO


def link_package(link, target):
    """Make `link` (a folder in the throwaway home's plugins/) show `target`. A symlink; on Windows,
    where a symlink needs a privilege, a junction, and a copy if that fails too."""
    link, target = Path(link), Path(target)
    try:
        link.symlink_to(target, target_is_directory=True)
        return
    except OSError:
        if not _windows():
            raise
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if made.returncode != 0:
        shutil.copytree(target, link, ignore=shutil.ignore_patterns("__pycache__"))

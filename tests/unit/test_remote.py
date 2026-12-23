"""The ssh layer: command building, quoting, and clear errors.

ssh is replaced by tests/fake_ssh (runs the command locally; see its docstring for the
FAKE_SSH_* switches). The module is imported inside each test: a missing
claude_code_sessions.remote must fail the tests, not skip them.
"""
import json
import re
import shlex
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fakes import bash_path, FAKE_SSH_WORDS, msys_path, ssh_words, write_script

HOST = "box1"


def remote_mod():
    from claude_code_sessions import remote

    return remote


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch):
    """A login shell and `~` must never touch the real home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    return home


def make_remote():
    return remote_mod().Remote(host=HOST, ssh=FAKE_SSH_WORDS)


def py(code, *args):
    return [sys.executable, "-c", code, *args]


MARKER_PREFIX = "printf '\\n%s\\n' "
MARKER = re.compile(r"hccs-[0-9a-f]{32}")


def marker_and_rest(last):
    """Split the ssh command word `bash -lc <inner>` into the per-call marker and what follows it.

    The marker is random per call, so it is checked for its format and its place (first, as its
    own word), never for its value. The rest is returned for an exact comparison by the caller.
    """
    assert last.startswith("bash -lc "), last
    [inner] = shlex.split(last[len("bash -lc "):])
    assert inner.startswith(MARKER_PREFIX), inner
    after = inner[len(MARKER_PREFIX):]
    marker, sep, rest = after.partition(" && ")
    assert sep, inner
    assert MARKER.fullmatch(marker), marker
    # the whole word is exactly what the module must have built from that marker
    assert last == "bash -lc " + shlex.quote(MARKER_PREFIX + marker + " && " + rest)
    return marker, rest


def test_argv_is_quoted(tmp_path):
    victim = tmp_path / "x"
    victim.write_text("keep")
    evil = "a'; rm -rf x"
    argv = py("import json,sys; print(json.dumps(sys.argv[1:]))", evil, "b c", "$HOME", "")

    done = remote_mod().run(make_remote(), argv, cwd=str(tmp_path))

    assert done.rc == 0, done.err
    assert json.loads(done.out) == [evil, "b c", "$HOME", ""]
    assert victim.read_text() == "keep"


def test_command_line_sent_to_ssh(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    cwd = "/tmp"
    argv = ["true", "it's"]

    remote_mod().run(make_remote(), argv, cwd=cwd)

    [received] = [json.loads(line) for line in log.read_text().splitlines()]
    assert received[:-1] == [
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        HOST,
        "--",
    ]
    _, rest = marker_and_rest(received[-1])
    assert rest == "cd " + shlex.quote(cwd) + " && exec " + shlex.join(argv)


def test_cwd_none_builds_no_cd(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    argv = ["echo", "hi there"]

    done = remote_mod().run(make_remote(), argv)

    [received] = [json.loads(line) for line in log.read_text().splitlines()]
    _, rest = marker_and_rest(received[-1])
    assert rest == "exec " + shlex.join(argv)
    assert "cd " not in rest
    assert done.out == "hi there\n"


def test_cwd_is_quoted_as_one_path(tmp_path):
    odd = tmp_path / "it's a dir"
    odd.mkdir()

    done = remote_mod().run(make_remote(), ["pwd", "-P"], cwd=str(odd))

    assert done.rc == 0, done.err
    assert done.out.strip() == bash_path(odd.resolve())


def test_cwd_tilde_expands(fake_home):
    (fake_home / "x").mkdir()

    done = remote_mod().run(make_remote(), ["pwd", "-P"], cwd="~/x")

    assert done.rc == 0, done.err
    assert done.out.strip() == bash_path((fake_home / "x").resolve())


def test_cwd_tilde_rest_is_still_quoted(fake_home):
    odd = fake_home / "my dir; echo pwned"
    odd.mkdir()

    done = remote_mod().run(make_remote(), ["pwd", "-P"], cwd="~/my dir; echo pwned")

    assert done.rc == 0, done.err
    assert done.out.strip() == bash_path(odd.resolve())


def test_run_returns_exit_code_and_streams():
    argv = py("import sys; print('o'); print('e', file=sys.stderr); sys.exit(3)")

    done = remote_mod().run(make_remote(), argv)

    assert (done.rc, done.out, done.err) == (3, "o\n", "e\n")


def test_stdin_reaches_the_command():
    done = remote_mod().run(make_remote(), ["cat"], stdin="line one\nline two\n")

    assert done.rc == 0, done.err
    assert done.out == "line one\nline two\n"


def fake_windows_subprocess_run(monkeypatch, out_text="gr\u00fc\u00dfe\n"):
    """Replace subprocess.run by what Popen does on win32, and record the bytes the child reads.

    In text mode (text, universal_newlines, encoding or errors given) Popen wraps the child's
    stdin in a TextIOWrapper with newline=None, which writes every "\\n" as os.linesep, "\\r\\n"
    on Windows. On POSIX `_communicate` encodes the input itself, so Linux never shows it.
    Binary mode passes the bytes as given. The child answers with a login-free marker line
    and `out_text`, as str in text mode and as UTF-8 bytes in binary mode.
    """
    seen = {}

    def run(cmd, input=None, capture_output=False, text=None, universal_newlines=None,
            encoding=None, errors=None, timeout=None, stdin=None, **_):
        text_mode = bool(text or universal_newlines or encoding or errors)
        if input is not None:
            if text_mode:
                assert isinstance(input, str), "text mode takes str, got %r" % type(input)
                seen["stdin"] = input.replace("\n", "\r\n").encode(encoding or "utf-8")
            else:
                assert isinstance(input, bytes), "binary mode takes bytes, got %r" % type(input)
                seen["stdin"] = input
        marker = MARKER.search(cmd[-1]).group(0)
        out = "\n%s\n%s" % (marker, out_text)
        seen["text_mode"] = text_mode
        return subprocess.CompletedProcess(
            cmd, 0, out if text_mode else out.encode("utf-8"), "" if text_mode else b"")

    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_stdin_reaches_the_child_as_exactly_the_utf8_of_the_text(monkeypatch):
    seen = fake_windows_subprocess_run(monkeypatch)
    text = "#!/bin/sh\necho gr\u00fc\u00dfe \u2713\n\nexit 0\n"

    remote_mod().run(make_remote(), ["sh"], stdin=text)

    assert seen["stdin"] == text.encode("utf-8")
    assert b"\r" not in seen["stdin"]


def test_output_comes_back_as_text_whatever_mode_the_child_is_read_in(monkeypatch):
    fake_windows_subprocess_run(monkeypatch)

    done = remote_mod().run(make_remote(), ["echo"], stdin="x\n")

    assert isinstance(done.out, str) and isinstance(done.err, str)
    assert done.out == "gr\u00fc\u00dfe\n"
    assert done.err == ""


def record_subprocess_run(monkeypatch):
    """Wrap subprocess.run as the remote module sees it; return the list of captured kwargs."""
    calls = []
    real = subprocess.run

    def spy(cmd, **kwargs):
        calls.append(kwargs)
        return real(cmd, **kwargs)

    monkeypatch.setattr(remote_mod().subprocess, "run", spy)
    return calls


def test_stdin_goes_to_subprocess_as_utf8_bytes_with_lf_kept(monkeypatch):
    # In text mode Windows turns "\n" into "\r\n" on the way to the child; the Linux host's bash
    # then fails on the CRLF script. Bytes are written as they are, on every OS.
    calls = record_subprocess_run(monkeypatch)
    text = "#!/bin/bash\necho 'gr\u00fc\u00dfe \u2603'\n\nexit 0\n"

    done = remote_mod().run(make_remote(), ["cat"], stdin=text)

    [kwargs] = calls
    assert isinstance(kwargs["input"], bytes)
    assert kwargs["input"] == text.encode("utf-8")
    assert b"\r" not in kwargs["input"]
    assert not kwargs.get("text") and not kwargs.get("universal_newlines")
    assert kwargs.get("encoding") is None and kwargs.get("errors") is None
    assert done.rc == 0, done.err
    assert done.out == text


def test_stdin_bytes_leave_output_as_utf8_str_and_banner_stripped(login_profile, monkeypatch):
    calls = record_subprocess_run(monkeypatch)
    login_profile("echo 'banner line'")

    done = remote_mod().run(make_remote(), ["cat"], stdin="a\nb \u00e4\n")

    assert isinstance(calls[0]["input"], bytes)
    assert isinstance(done.out, str) and isinstance(done.err, str)
    assert done.out == "a\nb \u00e4\n"


def test_no_stdin_still_hands_devnull_and_no_input(monkeypatch):
    calls = record_subprocess_run(monkeypatch)

    done = remote_mod().run(make_remote(), ["cat"])

    [kwargs] = calls
    assert kwargs.get("input") is None
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert done.out == ""


def test_timeout_raises_remote_error(monkeypatch):
    monkeypatch.setenv("FAKE_SSH_MODE", "hang")
    mod = remote_mod()

    started = time.monotonic()
    with pytest.raises(mod.RemoteError) as caught:
        mod.run(make_remote(), ["true"], timeout=1)

    assert time.monotonic() - started < 10
    assert caught.value.reason == "timeout"
    assert caught.value.host == HOST
    assert HOST in str(caught.value)


def test_ssh_exit_255_is_unreachable(monkeypatch):
    monkeypatch.setenv("FAKE_SSH_MODE", "refused")
    mod = remote_mod()

    with pytest.raises(mod.RemoteError) as caught:
        mod.run(make_remote(), ["true"])

    assert caught.value.reason == "unreachable"
    assert caught.value.host == HOST
    assert HOST in str(caught.value)


def test_ssh_exit_255_permission_denied_is_auth(monkeypatch):
    monkeypatch.setenv("FAKE_SSH_MODE", "auth")
    mod = remote_mod()

    with pytest.raises(mod.RemoteError) as caught:
        mod.run(make_remote(), ["true"])

    assert caught.value.reason == "auth"
    assert caught.value.host == HOST
    assert HOST in str(caught.value)


def test_command_exit_1_is_returned_not_raised():
    # Only exit 255 is ssh's own failure; any other code belongs to the remote command.
    done = remote_mod().run(make_remote(), py("import sys; sys.exit(1)"))

    assert done.rc == 1


def test_spawn_gives_text_pipes_and_runs_in_cwd(tmp_path):
    proc = remote_mod().spawn(make_remote(), ["cat"], cwd=str(tmp_path))
    try:
        assert isinstance(proc, subprocess.Popen)
        proc.stdin.write("ping\n")
        proc.stdin.flush()
        assert proc.stdout.readline() == "ping\n"
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# --- Fix round 1 ---------------------------------------------------------------------------

REPO = Path(__file__).resolve().parents[2]


def run_in_child(code, env_extra=None, timeout=30):
    """Run `code` in a fresh interpreter whose stdin is an open pipe nobody writes to."""
    env = {**os.environ, **(env_extra or {})}
    child = subprocess.Popen([sys.executable, "-c", code], cwd=REPO, env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        child.wait(timeout=timeout)
        out, err = child.stdout.read(), child.stderr.read()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        child.stdin.close()
    return child.returncode, out, err


@pytest.mark.parametrize("host", [
    "-oProxyCommand=touch x",
    "-oProxyCommand=touch",
    "-v",
    "bad host",
    "box1 -v",
    "box\n1",
    "box\x071",
    "box\t1",
    "",
])
def test_invalid_host_is_rejected_before_ssh_starts(host, tmp_path, monkeypatch):
    # Chosen contract: ValueError, raised at the latest by run (building the Remote may raise it).
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    mod = remote_mod()

    with pytest.raises(ValueError):
        mod.run(mod.Remote(host=host, ssh=FAKE_SSH_WORDS), ["true"])

    assert not log.exists() or log.read_text() == ""


def test_invalid_host_is_rejected_by_spawn_too(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    mod = remote_mod()

    with pytest.raises(ValueError):
        mod.spawn(mod.Remote(host="-oProxyCommand=touch x", ssh=FAKE_SSH_WORDS), ["true"])

    assert not log.exists() or log.read_text() == ""


@pytest.mark.parametrize("host", ["box1", "user@box1", "box.example-1.org", "a_b", "7box"])
def test_valid_hosts_are_accepted(host):
    mod = remote_mod()

    done = mod.run(mod.Remote(host=host, ssh=FAKE_SSH_WORDS), ["echo", "ok"])

    assert done.out == "ok\n"


def test_empty_argv_raises_value_error(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))

    with pytest.raises(ValueError):
        remote_mod().run(make_remote(), [])

    assert not log.exists() or log.read_text() == ""


def test_run_without_stdin_does_not_inherit_callers_stdin():
    code = (
        "from claude_code_sessions import remote\n"
        "r = remote.Remote(host='box1', ssh=%r)\n"
        "d = remote.run(r, ['cat'], timeout=5)\n"
        "print(repr(d.out))\n"
    ) % (FAKE_SSH_WORDS,)

    rc, out, err = run_in_child(code, timeout=20)

    assert rc == 0, err[-1500:]
    assert out.strip() == "''"


def test_output_is_utf8_whatever_the_callers_locale():
    code = (
        "import json, sys\n"
        "from claude_code_sessions import remote\n"
        "r = remote.Remote(host='box1', ssh=%r)\n"
        "payload = \"import sys; sys.stdout.buffer.write('Gr\\\\u00fc\\\\u00dfe \\\\u2713'.encode() + b'\\\\xff\\\\xfe!')\"\n"
        "d = remote.run(r, [sys.executable, '-c', payload])\n"
        "print(json.dumps(d.out))\n"
    ) % (FAKE_SSH_WORDS,)
    env = {"LC_ALL": "C", "LANG": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0",
           "PYTHONIOENCODING": "utf-8"}

    rc, out, err = run_in_child(code, env_extra=env)

    assert rc == 0, err[-1500:]
    text = json.loads(out)
    assert text.startswith("Gr\u00fc\u00dfe \u2713")
    assert text.endswith("!")
    assert "\ufffd" in text


# --- k18: login profile output on stdout ---------------------------------------------------
#
# A login shell may print to stdout before the command runs (motd-like echo, nvm/conda banners).
# Chosen contract (main agent): every remote line prints a marker line unique to the call before
# anything else; everything up to and including the first line that is exactly the marker is
# login noise and is dropped. The tests never name the marker: they only see what `run` returns
# and, where needed, the command line fake_ssh logged. The profile is a real
# $HOME/.bash_profile under the throwaway HOME (see tests/conftest.py).

COMMAND_OUT = "first line\nsecond line\n"


def printing(text):
    return py("import sys; sys.stdout.write(sys.argv[1])", text)


@pytest.mark.parametrize("banner_code", [
    "printf 'Welcome to box1\\n'",
    "printf 'Welcome to box1\\n\\nUpdates: 3 pending\\n'",
    "printf 'Welcome to box1'",
    "printf '\\n\\n'",
    "printf 'nvm: using v20\\n'; printf 'conda: base active'",
], ids=["one-line", "several-lines", "no-trailing-newline", "only-newlines", "two-printers"])
def test_run_out_is_only_the_commands_output_despite_login_banner(login_profile, banner_code):
    login_profile(banner_code)

    done = remote_mod().run(make_remote(), printing(COMMAND_OUT))

    assert done.rc == 0, done.err
    assert done.out == COMMAND_OUT


def test_run_with_banner_and_cwd_keeps_the_commands_output(login_profile, tmp_path):
    login_profile("printf 'Welcome to box1'")
    work = tmp_path / "work dir"
    work.mkdir()

    done = remote_mod().run(make_remote(), ["pwd", "-P"], cwd=str(work))

    assert done.rc == 0, done.err
    assert done.out == bash_path(work.resolve()) + "\n"


def test_command_without_output_gives_empty_out_despite_banner(login_profile):
    login_profile("printf 'Welcome to box1'")

    done = remote_mod().run(make_remote(), ["true"])

    assert (done.rc, done.out) == (0, "")


def test_command_output_that_does_not_end_in_a_newline_is_kept(login_profile):
    login_profile("printf 'Welcome to box1'")

    done = remote_mod().run(make_remote(), printing("no newline at the end"))

    assert done.out == "no newline at the end"


def test_stdin_still_reaches_the_command_despite_banner(login_profile):
    login_profile("printf 'Welcome to box1\\n'")

    done = remote_mod().run(make_remote(), ["cat"], stdin="line one\nline two\n")

    assert done.out == "line one\nline two\n"


def test_banner_on_stderr_stays_on_stderr(login_profile):
    login_profile("printf 'Welcome to box1\\n'; printf 'warning: motd\\n' >&2")

    done = remote_mod().run(make_remote(), printing("x\n"))

    assert done.out == "x\n"
    assert "warning: motd" in done.err


def test_exit_code_is_the_commands_despite_banner(login_profile):
    login_profile("printf 'Welcome to box1\\n'")

    done = remote_mod().run(make_remote(), py("import sys; print('o'); sys.exit(3)"))

    assert (done.rc, done.out) == (3, "o\n")


def test_banner_that_looks_like_command_output_is_still_dropped(login_profile):
    # What the profile prints is noise whatever it looks like, e.g. a JSON line.
    login_profile("printf '{\"type\":\"result\"}\\n'")

    done = remote_mod().run(make_remote(), printing("real\n"))

    assert done.out == "real\n"


def test_output_is_unchanged_when_the_marker_never_came(login_profile):
    # The login profile ends the shell before the command's line ran: no marker, so no cutting.
    login_profile("printf 'profile says bye\\n'; exit 7")

    done = remote_mod().run(make_remote(), printing("never runs\n"))

    assert done.rc == 7
    assert done.out == "profile says bye\n"


def test_marker_is_different_on_every_call(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    mod = remote_mod()

    mod.run(make_remote(), ["true"])
    mod.run(make_remote(), ["true"])

    first, second = [json.loads(line)[-1] for line in log.read_text().splitlines()]
    assert first != second, "two calls sent the same command line, so they share a marker"


# A command that prints every word of the command line ssh was given, one per line (plus the
# lines of a marker-like shape): whatever the marker is, it is among those words, and `run` must
# keep all of them, because they come after the real marker. The command also writes what it
# printed to a side file, so the expected output does not come from the code under test.
ECHO_COMMAND_LINE = """
import json, os, shlex, sys
last = open(sys.argv[1]).read().splitlines()[-1]
words = []
for outer in shlex.split(json.loads(last)[-1]):
    words.append(outer)
    try:
        words.extend(shlex.split(outer))
    except ValueError:
        pass
lines = [w for w in words if "\\n" not in w and w] + ["MARKER-0123456789abcdef", "---", ""]
text = "\\n".join(lines) + "\\n"
open(sys.argv[2], "w").write(text)
sys.stdout.write(text)
"""


def test_output_resembling_a_marker_after_the_real_one_is_kept(login_profile, tmp_path, monkeypatch):
    log, printed = tmp_path / "ssh.log", tmp_path / "printed.txt"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    login_profile("printf 'Welcome to box1'")

    done = remote_mod().run(make_remote(), py(ECHO_COMMAND_LINE, str(log), str(printed)))

    assert done.rc == 0, done.err
    assert printed.read_text().count("\n") >= 4
    assert done.out == printed.read_text()


def test_banner_the_same_text_as_the_first_output_line_cuts_only_the_banner(login_profile):
    login_profile("printf 'same\\n'")

    done = remote_mod().run(make_remote(), printing("same\nsame\n"))

    assert done.out == "same\nsame\n"


# --- k18 fix round 1: the stream of `spawn` -------------------------------------------------
#
# `proc.stdout` of `spawn` must hide the login output over every way a text stream is read:
# iteration, readline(), read(), readlines(). (communicate() is not supported: its docstring says
# so, and the messenger does not use it.)

READERS = ["iterate", "readline", "read", "readlines"]


def read_all(stream, how):
    if how == "iterate":
        return "".join(stream)
    if how == "readline":
        parts = []
        while True:
            line = stream.readline()
            if not line:
                return "".join(parts)
            parts.append(line)
    if how == "read":
        return stream.read()
    return "".join(stream.readlines())


def spawned_output(argv, how, remote=None, cwd=None):
    """spawn `argv`, read its whole stdout the given way, return (text, exit code)."""
    proc = remote_mod().spawn(remote or make_remote(), argv, cwd=cwd)
    try:
        proc.stdin.close()
        text = read_all(proc.stdout, how)
        return text, proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


@pytest.mark.parametrize("how", READERS)
@pytest.mark.parametrize("banner_code", [
    "printf 'Welcome to box1\\n'",
    "printf 'Welcome to box1'",
    "printf 'nvm: using v20\\n\\nUpdates: 3 pending\\n'",
])
def test_spawn_stdout_drops_login_banner_on_every_read_path(login_profile, banner_code, how):
    login_profile(banner_code)

    text, rc = spawned_output(printing(COMMAND_OUT), how)

    assert rc == 0
    assert text == COMMAND_OUT


@pytest.mark.parametrize("how", READERS)
def test_spawn_stdout_without_banner_is_unchanged_on_every_read_path(how):
    text, rc = spawned_output(printing(COMMAND_OUT), how)

    assert rc == 0
    assert text == COMMAND_OUT


@pytest.mark.parametrize("how", READERS)
def test_spawn_stdout_ends_cleanly_with_unchanged_text_when_the_marker_never_came(login_profile, how):
    login_profile("printf 'profile says bye\\n'; exit 7")

    text, rc = spawned_output(printing("never runs\n"), how)

    assert rc == 7
    assert text == "profile says bye\n"


@pytest.mark.parametrize("how", READERS)
def test_spawn_stdout_keeps_marker_like_lines_after_the_real_marker(login_profile, tmp_path,
                                                                    monkeypatch, how):
    log, printed = tmp_path / "ssh.log", tmp_path / "printed.txt"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    login_profile("printf 'Welcome to box1'")

    text, rc = spawned_output(py(ECHO_COMMAND_LINE, str(log), str(printed)), how)

    assert rc == 0
    assert printed.read_text().count("\n") >= 4
    assert text == printed.read_text()


def test_spawn_stdout_interactive_readline_sees_lines_as_they_come(login_profile):
    login_profile("printf 'Welcome to box1\\n'")
    proc = remote_mod().spawn(make_remote(), ["cat"])
    try:
        proc.stdin.write("ping\n")
        proc.stdin.flush()
        assert proc.stdout.readline() == "ping\n"
        proc.stdin.write("pong\n")
        proc.stdin.flush()
        assert proc.stdout.readline() == "pong\n"
        proc.stdin.close()
        assert proc.stdout.read() == ""
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# A terminal turns "\n" into "\r\n"; the marker line then ends in "\r\n". Here ssh is a wrapper
# that does that to everything the command prints, as ssh with a tty would.
CRLF_SSH = """#!{python}
import subprocess, sys
p = subprocess.run([*{fake!r}, *sys.argv[1:]], stdout=subprocess.PIPE)
sys.stdout.buffer.write(p.stdout.replace(b"\\r\\n", b"\\n").replace(b"\\n", b"\\r\\n"))
sys.exit(p.returncode)
"""


@pytest.fixture
def crlf_remote(tmp_path):
    wrapper = tmp_path / "crlf_ssh"
    write_script(wrapper, CRLF_SSH.format(python=sys.executable, fake=FAKE_SSH_WORDS))
    return remote_mod().Remote(host=HOST, ssh=ssh_words(wrapper))


def test_run_marker_line_ending_in_crlf_is_still_found(login_profile, crlf_remote):
    login_profile("printf 'Welcome to box1\\n'")

    done = remote_mod().run(crlf_remote, printing("real\n"))

    assert done.rc == 0, done.err
    assert done.out.replace("\r", "") == "real\n"
    assert "Welcome" not in done.out


@pytest.mark.parametrize("how", READERS)
def test_spawn_marker_line_ending_in_crlf_is_still_found(login_profile, crlf_remote, how):
    login_profile("printf 'Welcome to box1\\n'")

    text, rc = spawned_output(printing("real\n"), how, remote=crlf_remote)

    assert rc == 0
    assert text.replace("\r", "") == "real\n"
    assert "Welcome" not in text


def test_the_crlf_ssh_does_not_double_a_line_end_that_is_crlf_already(login_profile, crlf_remote):
    # a program of a Windows test machine writes "\\r\\n" itself (k127)
    login_profile("printf 'Welcome to box1\\n'")

    done = remote_mod().run(crlf_remote, ["printf", "real\\r\\n"])

    assert done.rc == 0, done.err
    assert done.out.replace("\r", "") == "real\n"


# --- no console window under Hermes Desktop on Windows (k35) ---------------------------------

CREATE_NO_WINDOW = 0x08000000


class _FakeProc:
    """Stands in for a Popen: spawn() only needs attributes it can wrap or replace."""

    def __init__(self):
        import io

        self.stdin, self.stdout, self.stderr = io.StringIO(), io.StringIO(""), io.StringIO("")


def _pretend(monkeypatch, windows):
    """Make the remote module see Windows (sys.platform 'win32' and subprocess.CREATE_NO_WINDOW
    present) or not (sys.platform 'linux', no CREATE_NO_WINDOW). The decision must be taken per
    call, not at import time, or this switch cannot reach it. os.name is left alone."""
    if windows:
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW, raising=False)
    else:
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.delattr(subprocess, "CREATE_NO_WINDOW", raising=False)


def _stub_run(monkeypatch):
    calls = []

    def fake(cmd, **kwargs):
        calls.append(kwargs)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(remote_mod().subprocess, "run", fake)
    return calls


def _stub_popen(monkeypatch):
    calls = []

    def fake(cmd, **kwargs):
        calls.append(kwargs)
        return _FakeProc()

    monkeypatch.setattr(remote_mod().subprocess, "Popen", fake)
    return calls


def test_run_hides_the_console_window_on_windows(monkeypatch):
    """Contract: on Windows every ssh started by remote.run carries
    creationflags=subprocess.CREATE_NO_WINDOW (0x08000000), so Hermes Desktop opens no console.

    Hook relied on: sys.platform == "win32" and subprocess.CREATE_NO_WINDOW, both read at call time."""
    _pretend(monkeypatch, windows=True)
    calls = _stub_run(monkeypatch)

    remote_mod().run(make_remote(), ["true"])

    [kwargs] = calls
    assert kwargs.get("creationflags") == CREATE_NO_WINDOW


def test_spawn_hides_the_console_window_on_windows(monkeypatch):
    """Contract: on Windows remote.spawn starts its ssh with
    creationflags=subprocess.CREATE_NO_WINDOW (0x08000000).

    Hook relied on: sys.platform == "win32" and subprocess.CREATE_NO_WINDOW, both read at call time."""
    _pretend(monkeypatch, windows=True)
    calls = _stub_popen(monkeypatch)

    remote_mod().spawn(make_remote(), ["true"])

    [kwargs] = calls
    assert kwargs.get("creationflags") == CREATE_NO_WINDOW


def test_run_passes_no_creationflags_elsewhere(monkeypatch):
    """Contract: off Windows remote.run passes no non-zero creationflags (POSIX raises
    ValueError on them), and still runs the command."""
    _pretend(monkeypatch, windows=False)
    calls = record_subprocess_run(monkeypatch)

    done = remote_mod().run(make_remote(), ["echo", "hi"])

    assert done.rc == 0 and done.out == "hi\n"
    assert not calls[0].get("creationflags")


def test_spawn_passes_no_creationflags_elsewhere(monkeypatch):
    """Contract: off Windows remote.spawn passes no non-zero creationflags, and still starts."""
    _pretend(monkeypatch, windows=False)
    calls = []
    real = subprocess.Popen

    def spy(cmd, **kwargs):
        calls.append(kwargs)
        return real(cmd, **kwargs)

    monkeypatch.setattr(remote_mod().subprocess, "Popen", spy)

    proc = remote_mod().spawn(make_remote(), ["echo", "hi"])
    try:
        assert proc.stdout.readline() == "hi\n"
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)
        proc.stdout.close()
        proc.stderr.close()

    assert not calls[0].get("creationflags")


def test_lone_surrogate_in_stdin_does_not_raise_and_is_replaced(monkeypatch):
    # json.loads of tool arguments can yield a lone surrogate; a strict encode would raise.
    calls = record_subprocess_run(monkeypatch)
    text = "a\ud800b"

    done = remote_mod().run(make_remote(), ["cat"], stdin=text)

    [kwargs] = calls
    assert kwargs["input"] == b"a?b" == text.encode("utf-8", "replace")
    assert done.rc == 0, done.err
    assert done.out == "a?b"

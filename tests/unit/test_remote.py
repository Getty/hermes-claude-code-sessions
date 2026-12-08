"""The ssh layer: command building, quoting, and clear errors.

ssh is replaced by tests/fake_ssh (runs the command locally; see its docstring for the
FAKE_SSH_* switches). The module is imported inside each test: a missing
claude_code_sessions.remote must fail the tests, not skip them.
"""
import json
import shlex
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

FAKE_SSH = str(Path(__file__).resolve().parent.parent / "fake_ssh")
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
    return remote_mod().Remote(host=HOST, ssh=(FAKE_SSH,))


def py(code, *args):
    return [sys.executable, "-c", code, *args]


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
    assert received == [
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        HOST,
        "--",
        "bash -lc " + shlex.quote("cd " + shlex.quote(cwd) + " && exec " + shlex.join(argv)),
    ]


def test_cwd_none_builds_no_cd(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    argv = ["echo", "hi there"]

    done = remote_mod().run(make_remote(), argv)

    [received] = [json.loads(line) for line in log.read_text().splitlines()]
    assert received[-1] == "bash -lc " + shlex.quote("exec " + shlex.join(argv))
    assert done.out == "hi there\n"


def test_cwd_is_quoted_as_one_path(tmp_path):
    odd = tmp_path / "it's a dir"
    odd.mkdir()

    done = remote_mod().run(make_remote(), ["pwd", "-P"], cwd=str(odd))

    assert done.rc == 0, done.err
    assert Path(done.out.strip()) == odd.resolve()


def test_cwd_tilde_expands(fake_home):
    (fake_home / "x").mkdir()

    done = remote_mod().run(make_remote(), ["pwd", "-P"], cwd="~/x")

    assert done.rc == 0, done.err
    assert Path(done.out.strip()) == (fake_home / "x").resolve()


def test_cwd_tilde_rest_is_still_quoted(fake_home):
    odd = fake_home / "my dir; echo pwned"
    odd.mkdir()

    done = remote_mod().run(make_remote(), ["pwd", "-P"], cwd="~/my dir; echo pwned")

    assert done.rc == 0, done.err
    assert Path(done.out.strip()) == odd.resolve()


def test_run_returns_exit_code_and_streams():
    argv = py("import sys; print('o'); print('e', file=sys.stderr); sys.exit(3)")

    done = remote_mod().run(make_remote(), argv)

    assert (done.rc, done.out, done.err) == (3, "o\n", "e\n")


def test_stdin_reaches_the_command():
    done = remote_mod().run(make_remote(), ["cat"], stdin="line one\nline two\n")

    assert done.rc == 0, done.err
    assert done.out == "line one\nline two\n"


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
        mod.run(mod.Remote(host=host, ssh=(FAKE_SSH,)), ["true"])

    assert not log.exists() or log.read_text() == ""


def test_invalid_host_is_rejected_by_spawn_too(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    mod = remote_mod()

    with pytest.raises(ValueError):
        mod.spawn(mod.Remote(host="-oProxyCommand=touch x", ssh=(FAKE_SSH,)), ["true"])

    assert not log.exists() or log.read_text() == ""


@pytest.mark.parametrize("host", ["box1", "user@box1", "box.example-1.org", "a_b", "7box"])
def test_valid_hosts_are_accepted(host):
    mod = remote_mod()

    done = mod.run(mod.Remote(host=host, ssh=(FAKE_SSH,)), ["echo", "ok"])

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
        "r = remote.Remote(host='box1', ssh=(%r,))\n"
        "d = remote.run(r, ['cat'], timeout=5)\n"
        "print(repr(d.out))\n"
    ) % FAKE_SSH

    rc, out, err = run_in_child(code, timeout=20)

    assert rc == 0, err[-1500:]
    assert out.strip() == "''"


def test_output_is_utf8_whatever_the_callers_locale():
    code = (
        "import json, sys\n"
        "from claude_code_sessions import remote\n"
        "r = remote.Remote(host='box1', ssh=(%r,))\n"
        "payload = \"import sys; sys.stdout.buffer.write('Gr\\\\u00fc\\\\u00dfe \\\\u2713'.encode() + b'\\\\xff\\\\xfe!')\"\n"
        "d = remote.run(r, [sys.executable, '-c', payload])\n"
        "print(json.dumps(d.out))\n"
    ) % FAKE_SSH
    env = {"LC_ALL": "C", "LANG": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0",
           "PYTHONIOENCODING": "utf-8"}

    rc, out, err = run_in_child(code, env_extra=env)

    assert rc == 0, err[-1500:]
    text = json.loads(out)
    assert text.startswith("Gr\u00fc\u00dfe \u2713")
    assert text.endswith("!")
    assert "\ufffd" in text

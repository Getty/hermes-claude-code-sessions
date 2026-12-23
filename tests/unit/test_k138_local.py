"""Card k138: a Remote proven to be this machine runs the plain reads without ssh.

Held here: what such a read gets (a clean environment, a timeout that always ends, the program's own exit
code), and that everything which changes something still goes over ssh.
"""
import dataclasses
import os
import shlex
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_sessions import here, permissions, remote, sessions, tools
from claude_code_sessions.registry import Entry
from claude_code_sessions.remote import Remote, RemoteError

from fakes import posix_only
from k138_world import MARKERS, SPOOL, UUID, Hermes, agent, clock, script, world  # noqa: F401

pytestmark = posix_only("the stand-in machine uses process groups, setsid and /proc")


def gone(pid):
    stat = Path("/proc/%d/stat" % pid)
    return not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


# --- what a read without ssh gets ------------------------------------------------------------------

def test_a_proven_remote_reads_without_ssh(world):
    got = world.proven()
    assert [i.id for i in sessions.list_sessions(got)] == ["11111111"]
    assert sessions.remote_home(got) == str(world.home)
    assert remote.run(got, ["pwd"]).out.strip() == str(world.home)
    assert world.ssh_calls() == []


def test_no_variable_of_the_hermes_process_reaches_a_local_call(world):
    done = remote.run(world.proven(), ["env"])
    seen = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
    assert done.rc == 0 and world.ssh_calls() == []
    assert not set(MARKERS) & set(seen), sorted(set(MARKERS) & set(seen))
    assert "marker-of-the-hermes-process" not in done.out
    assert set(seen) <= {"HOME", "USER", "LOGNAME", "SHELL", "PATH", "PWD", "OLDPWD", "SHLVL", "_"}, sorted(seen)
    assert seen["HOME"] == str(world.home) and seen["USER"] == "me"


def test_what_the_login_profile_prints_is_not_part_of_the_output(world):
    assert remote.run(world.proven(), ["echo", "hi"]).out == "hi\n"


@pytest.mark.parametrize("rc", [0, 3, 255])
def test_the_exit_code_is_the_programs_also_255(world, rc):
    done = remote.run(world.proven(), ["sh", "-c", "echo e >&2; exit %d" % rc])
    assert (done.rc, done.err) == (rc, "e\n")


def test_a_timeout_ends_the_call_and_the_tree_though_a_daemon_holds_the_output(world):
    got = world.proven()
    child, daemon = world.tmp / "child", world.tmp / "daemon"
    code = ("sleep 30 & echo $! >%s; setsid sh -c 'echo $$ >%s; exec sleep 4' & sleep 30"
            % (shlex.quote(str(child)), shlex.quote(str(daemon))))
    started = time.monotonic()
    with pytest.raises(RemoteError) as caught:
        remote.run(got, ["bash", "-c", code], timeout=1)
    assert time.monotonic() - started < 3
    assert caught.value.reason == "timeout"
    assert "ssh" not in str(caught.value), "no ssh ran, the error must not blame it"
    time.sleep(0.2)
    assert gone(int(child.read_text())), "a grandchild outlived the timeout"
    os.kill(int(daemon.read_text()), 9)  # it left the process group: nobody else ends it here


def test_what_hangs_without_ssh_is_asked_over_ssh_again(world):
    got = world.proven()
    with pytest.raises(RemoteError):
        remote.run(got, ["sleep", "9"], timeout=0.5)
    assert here.reading(world.remote()).local is None


def test_a_background_child_that_keeps_the_output_does_not_hold_the_call(world):
    got = world.proven()
    pid = world.tmp / "daemon"
    started = time.monotonic()
    done = remote.run(got, ["bash", "-c", "setsid sleep 5 & echo $! >%s; echo hi" % shlex.quote(str(pid))])
    assert done.out == "hi\n" and time.monotonic() - started < 3
    os.kill(int(pid.read_text()), 9)


def test_the_overall_deadline_cuts_the_timeout(world):
    got = dataclasses.replace(world.proven(), deadline=time.monotonic() + 1)
    started = time.monotonic()
    with pytest.raises(RemoteError) as caught:
        remote.run(got, ["sleep", "9"], timeout=30)
    assert time.monotonic() - started < 3 and caught.value.reason == "timeout"


def test_after_the_deadline_nothing_is_started(world):
    got = dataclasses.replace(world.proven(), deadline=time.monotonic() - 1)
    with pytest.raises(RemoteError, match="overall time"):
        remote.run(got, ["sh", "-c", "touch %s" % shlex.quote(str(world.tmp / "ran"))])
    assert not (world.tmp / "ran").exists()


def test_an_account_without_a_home_is_a_remote_error_and_ends_local_reading(world, monkeypatch):
    got = world.proven()
    monkeypatch.setattr(remote, "_account", lambda: (str(world.tmp / "none"), "me", "/bin/bash"))
    with pytest.raises(RemoteError, match="cannot start") as caught:
        remote.run(got, ["true"])
    assert "ssh" not in str(caught.value)
    assert here.reading(world.remote()).local is None


# --- the Windows form, as far as a fake shows it ---------------------------------------------------

@pytest.fixture
def windows_form(world, monkeypatch):
    """`PATH` and `USERPROFILE` of a Windows user, and a record of what is started."""
    script(world.home / "bin/cygpath", '#!/bin/sh\necho "$2"\n')
    monkeypatch.setenv("PATH", "%s:/usr/bin:/bin" % (world.home / "bin"))
    monkeypatch.setenv("USERPROFILE", str(world.home))
    monkeypatch.setenv("COMPUTERNAME", "PC")
    started, real = [], subprocess.Popen
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)

    def recording(cmd, **kwargs):
        flags = kwargs.pop("creationflags", 0)  # a posix Popen refuses it
        stdin = kwargs.get("stdin")
        data = None
        if hasattr(stdin, "read"):
            data = stdin.read()
            stdin.seek(0)
        started.append({"cmd": cmd, "flags": flags, "env": kwargs.get("env"), "stdin": data})
        return real(cmd, **kwargs)

    monkeypatch.setattr(remote.subprocess, "Popen", recording)
    return started


def local_windows(world):
    return Remote("localhost", os="windows", bash=world.gitbash, local=lambda why: None)


def test_windows_starts_bash_itself_with_the_script_on_stdin_and_no_window(world, windows_form):
    done = remote.run(local_windows(world), ["printf", "%s", "ü"])
    assert (done.rc, done.out) == (0, "ü") and world.ssh_calls() == []
    one = windows_form[0]
    assert one["cmd"] == [world.gitbash, "-lc", remote.BASH_READER]
    assert one["stdin"].endswith(b"\0") and one["stdin"].count(b"\0") == 1
    assert "exec printf %s 'ü'".encode() in one["stdin"]
    assert one["flags"] == 0x08000000, "CREATE_NO_WINDOW and nothing else (no DETACHED_PROCESS)"


def test_windows_passes_a_fixed_list_of_variables(world, windows_form):
    done = remote.run(local_windows(world), ["sh", "-c", 'printf "%s|" "$HOME" "$COMPUTERNAME"; env'])
    assert done.out.startswith("%s|PC|" % world.home)
    env = windows_form[0]["env"]
    assert set(env) == {name for name in remote._WINDOWS_NAMES if name in os.environ}
    assert not set(MARKERS) & set(env) and "HOME" not in env
    assert "marker-of-the-hermes-process" not in done.out


def test_a_windows_timeout_kills_the_tree_with_taskkill(world, windows_form, monkeypatch):
    log = world.tmp / "taskkill.log"
    monkeypatch.delattr(os, "killpg")  # as on Windows
    script(world.home / "bin/taskkill", '#!/bin/sh\necho "$@" >>%s\n' % shlex.quote(str(log)))
    with pytest.raises(RemoteError) as caught:
        remote.run(local_windows(world), ["sleep", "9"], timeout=0.5)
    assert caught.value.reason == "timeout"
    assert log.read_text().startswith("/F /T /PID ")


# --- what is no read stays on ssh ------------------------------------------------------------------

def test_calls_with_input_or_a_folder_and_the_other_starters_go_over_ssh(world):
    got = world.proven()
    remote.run(got, ["true"], stdin="x")
    remote.run(got, ["true"], cwd="~/dev")
    remote.run_raw(got, "true")
    child = remote.spawn(got, ["true"])
    child.stdin.close()
    child.wait(10)
    assert len(world.ssh_calls()) == 4
    with pytest.raises(RemoteError):
        remote.run_native(got, ["claude"], timeout=5)  # the posix stand-in has no PowerShell: it fails over ssh
    assert len(world.ssh_calls()) == 5


def test_a_remote_nobody_proved_never_runs_locally(world):
    remote.run(world.remote(), ["true"])
    assert len(world.ssh_calls()) == 1


def test_start_and_answer_go_over_ssh_also_with_a_proven_host(world):
    got = world.proven()
    world.hook('[ "$1" = --bg ] && { echo "backgrounded · 4d925968"; exit; }\n')
    entry = Entry(name="a", host="localhost", path="~/dev", description="d")
    assert sessions.start(got, entry, "p", command="claude", permission_mode="default", name="n",
                          hook_settings="/s.json") == "4d925968"
    world.request()
    permissions.answer(got, "req1", "deny")
    assert len(world.ssh_calls()) == 2
    assert (world.home / SPOOL / "spool/req1.ans").exists()


def test_the_remote_of_the_tools_is_never_a_local_one(world):
    """`tools` change things: a proven host must not turn their Remote into a reading one."""
    world.proven()
    hosts = world.tmp / "hosts.yaml"
    hosts.write_text("hosts:\n  localhost: {commands: [claude]}\nentries: {}\n")
    hermes = Hermes(world)
    hermes.registry_path = hosts
    made = tools.remote_factory(hermes)("localhost")
    assert made.local is None and made.together is None


@pytest.fixture
def deps(world):
    hosts = world.tmp / "hosts.yaml"
    hosts.write_text("hosts:\n  localhost: {commands: [claude]}\nentries:\n"
                     "  a: {host: localhost, path: ~/dev, description: d}\n")
    hermes = Hermes(world)
    hermes.registry_path = hosts
    world.proven()
    return tools.Deps(hermes=hermes, registry_path=hosts, remote=tools.remote_factory(hermes))


def over_ssh(world, words):
    return [c for c in world.ssh_calls() if words in c]


def test_stop_of_a_proven_host_goes_over_ssh(world, deps):
    world.agents(agent(cwd=str(world.home / "dev")))
    done = tools._sessions_stop({"host": "localhost", "session": "11111111"}, deps,
                                approved=None)
    if done["status"] == "confirm_needed":
        done = tools._sessions_stop({"host": "localhost", "session": "11111111", "confirm": True}, deps,
                                    approved=done["description"])
    assert done["status"] == "ok", done
    assert over_ssh(world, "claude stop 11111111")
    assert (world.home / "claude.log").read_text().count("stop 11111111") == 1


def test_remove_of_a_proven_host_goes_over_ssh(world, deps):
    args = {"host": "localhost", "session": "11111111"}
    asked = tools._sessions_remove(args, deps)
    assert asked["status"] == "confirm_needed"
    assert tools._sessions_remove({**args, "confirm": True}, deps, approved=asked["description"])["status"] == "ok"
    assert over_ssh(world, "claude rm 11111111")
    assert (world.home / "claude.log").read_text().count("rm 11111111") == 1

"""Card k138: when is a host this machine? `here.reading` gives a local Remote only on a proof; anything
unequal, missing, failed or unknown stays with ssh, and nobody waits for the proof."""
import importlib
import logging
import os
import shlex
import sys
import threading
import time

import pytest

from claude_code_sessions import here
from claude_code_sessions.remote import Remote

import plugin_copy
from fakes import FAKE_SSH_WINDOWS, posix_only
from k138_world import SPOOL, agent, clock, script, world  # noqa: F401

pytestmark = posix_only("the stand-in machine is a posix one")

REAL_SPAWN = here._spawn  # taken at import, before any fixture replaces it


@pytest.fixture(autouse=True)
def _log_all(caplog):
    caplog.set_level(logging.INFO)


def stays(world, **more):
    """A proof ran (with a fake ssh) and did not hold."""
    here.reading(world.remote(**more))
    assert here.reading(world.remote(**more)).local is None


# --- which fact differs ----------------------------------------------------------------------------

# the answer over ssh, NUL by NUL: marker and random file, then the facts, the exit code of the list, the list
ALTER = """#!%s
import sys
parts = sys.stdin.buffer.read().split(b"\\0")
i = int(sys.argv[1])
if len(parts) > i:
    parts[i] = {8: b"1", 9: b"[]"}.get(i, parts[i] + b"x")
sys.stdout.buffer.write(b"\\0".join(parts))
"""


@pytest.mark.parametrize("field, why", [
    (0, "the random file is not there over ssh"), (1, "the user"), (2, "the home"), (3, "the claude found"),
    (4, "CLAUDE_CONFIG_DIR"), (5, "the CLAUDE variables"), (6, "the machine"), (7, "the namespace or profile"),
    (8, "the list of sessions"), (9, "not the same sessions")])
def test_one_fact_that_differs_over_ssh_keeps_ssh(world, caplog, field, why):
    script(world.tmp / "alter", ALTER % sys.executable)
    world.write_ssh(after="| %s %d" % (shlex.quote(str(world.tmp / "alter")), field))
    stays(world)
    assert why in caplog.text, caplog.text


def test_the_unaltered_answer_proves(world):
    script(world.tmp / "alter", ALTER % sys.executable)
    world.write_ssh(after="| %s 99" % shlex.quote(str(world.tmp / "alter")))
    assert world.proven()


# --- a fact nobody can tell, the same on both ways -------------------------------------------------

@pytest.mark.parametrize("hide, why", [
    ("id() { :; }; export -f id", "the user"),
    ('command() { [ "$2" = claude ] || builtin command "$@"; }; export -f command', "the claude found"),
    ('cat() { case $1 in */boot_id) return 1;; esac; /bin/cat "$@"; }; sysctl() { :; }; export -f cat sysctl',
     "the machine"),
    ("awk() { :; }; export -f awk", "the namespace or profile")])
def test_a_fact_that_is_unknown_on_both_ways_is_no_proof(world, caplog, hide, why):
    world.profile(hide)
    stays(world)
    assert "unknown: " + why in caplog.text, caplog.text


def test_a_list_that_fails_on_both_ways_is_no_proof(world, caplog):
    world.hook('[ "$1" = agents ] && { echo "[]"; exit 1; }\n')
    stays(world)
    assert "the list of sessions" in caplog.text


# --- another place, for real -----------------------------------------------------------------------

@pytest.mark.parametrize("variable", ["HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_SOMETHING"])
def test_an_ssh_login_with_another_environment_keeps_ssh(world, variable):
    (world.tmp / "other").mkdir()
    world.far[variable] = str(world.tmp / "other")
    world.write_ssh()
    stays(world)


def test_the_same_claude_found_through_another_path_is_the_same_place(world):
    world.far["PATH"] = "/usr/bin:/bin"
    world.write_ssh()
    assert world.proven()


def test_the_value_of_a_claude_variable_is_not_part_of_the_answer(world):
    """It can hold a token: names and a checksum only."""
    world.profile("export CLAUDE_TOKEN=very-secret")
    world.write_ssh(after="| tee -a %s" % shlex.quote(str(world.tmp / "seen")))
    assert world.proven()
    seen = (world.tmp / "seen").read_bytes()
    assert b"CLAUDE_TOKEN" in seen and b"very-secret" not in seen


def test_another_process_namespace_keeps_ssh(world):
    if os.system("unshare -Urpf --mount-proc true 2>/dev/null"):
        pytest.skip("unshare is not usable here")
    world.write_ssh(prefix="unshare -Urpf --mount-proc")
    stays(world)


def test_ssh_that_fails_keeps_ssh(world, caplog):
    world.write_ssh(before="exit 255")
    stays(world)
    assert not world.random_files()


def test_a_machine_without_the_plugin_folder_is_not_even_asked(world):
    (world.home / SPOOL).rename(world.home / "moved")
    stays(world)
    assert world.ssh_calls() == []


def test_the_same_paths_on_another_disk_keep_ssh(world, caplog):
    world.write_ssh(before="rm -f %s/.here-*" % shlex.quote(str(world.home / SPOOL)))
    stays(world)
    assert "random file" in caplog.text


def test_a_list_that_always_differs_keeps_ssh(world, caplog):
    world.hook('[ -n "$SSH_CLIENT" ] && [ "$1" = agents ] && { echo "[]"; exit; }\n')
    stays(world)
    assert "not the same sessions" in caplog.text


def test_a_session_that_starts_between_two_lists_is_no_difference(world):
    world.hook('[ "$(wc -l <"$HOME/claude.log")" = 1 ] && { echo "[]"; exit; }\n')
    assert world.proven()


def test_an_empty_list_on_a_posix_host_is_a_proof(world):
    world.agents()
    assert world.proven()


def test_only_localhost_of_the_backends_own_system_is_ever_asked(world, monkeypatch):
    held = []
    monkeypatch.setattr(here, "_spawn", held.append)
    words = world.remote().ssh
    others = [Remote(h, ssh=words) for h in ("box1", "localhost2", "127.0.0.2", "localhost.example")]
    others.append(world.remote(os="windows", bash=world.gitbash))  # the backend here is posix
    for r in others:
        assert here.reading(r) is r and here.reading(r) is r
    assert held == [] and world.ssh_calls() == []


def test_127_0_0_1_is_asked_like_localhost(world):
    r = Remote("127.0.0.1", ssh=world.remote().ssh)
    here.reading(r)
    assert here.reading(r).local is not None


def test_the_random_file_is_readable_by_this_user_only(world):
    world.hook('ls -l "$HOME/%s"/.here-* >>"$HOME/ls"\n' % SPOOL)
    world.proven()
    assert (world.home / "ls").read_text().startswith("-rw-------")


# --- the same on a Windows host --------------------------------------------------------------------

@pytest.fixture
def windows(world, tmp_path, monkeypatch):
    """A Windows backend whose `localhost` is itself: tests/fake_ssh_windows plays sshd, the profile is
    `C:\\Users\\jo` both ways (here a link of that name to the throwaway home)."""
    profile = "C:\\Users\\jo"
    (tmp_path / profile).symlink_to(world.home, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    path = "%s:/usr/bin:/bin" % (world.home / "bin")
    script(world.home / "bin/cygpath",
           '#!/bin/sh\nif [ "$2" = \'%s\' ]; then echo %s; else echo "$2"; fi\n'
           % (profile, shlex.quote(str(world.home))))
    monkeypatch.setenv("USERPROFILE", profile)
    monkeypatch.setenv("COMPUTERNAME", "PC")
    monkeypatch.setenv("PATH", path)
    env = {"HOME": str(world.home), "PATH": path, "COMPUTERNAME": "PC", "FAKE_WIN_SHELL": "powershell"}
    script(tmp_path / "winssh", "#!/bin/sh\nexec env -i %s %s %s \"$@\"\n" % (
        " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in env.items()), shlex.quote(sys.executable),
        shlex.quote(str(FAKE_SSH_WINDOWS))))
    monkeypatch.setattr(here, "backend_os", lambda: "windows")
    return Remote("localhost", os="windows", bash=world.gitbash, ssh=(str(tmp_path / "winssh"),))


def test_windows_is_proven_by_a_list_with_a_session(world, windows, caplog):
    here.reading(windows)
    assert here.reading(windows).local is not None, caplog.text


def test_an_empty_list_on_windows_proves_nothing(world, windows, caplog):
    """A login over ssh that sees no sessions at all would look exactly like this."""
    world.agents()
    here.reading(windows)
    assert here.reading(windows).local is None
    assert "no session to compare" in caplog.text, caplog.text


# --- when a proof runs and how long it holds -------------------------------------------------------

def test_nobody_waits_for_a_proof_and_many_callers_start_one(world, monkeypatch):
    monkeypatch.setattr(here, "_spawn", REAL_SPAWN)
    world.write_ssh(before="sleep 0.7")
    answers, gate = [], threading.Barrier(8)

    def ask():
        gate.wait(5)
        started = time.monotonic()
        answers.append((here.reading(world.remote()).local, time.monotonic() - started))

    callers = [threading.Thread(target=ask) for _ in range(8)]
    for t in callers:
        t.start()
    for t in callers:
        t.join(5)
    proofs = [t for t in threading.enumerate() if t.name == "claude_code_sessions-here"]
    assert len(proofs) == 1 and proofs[0].daemon
    assert [local for local, _ in answers] == [None] * 8
    assert max(took for _, took in answers) < 0.5
    proofs[0].join(15)
    assert here.reading(world.remote()).local is not None
    assert len(world.ssh_calls()) == 1


def test_a_failed_proof_is_tried_again_after_five_minutes_not_every_time(world, clock, monkeypatch):
    held = []
    monkeypatch.setattr(here, "_spawn", held.append)
    world.write_ssh(before="exit 255")
    here.reading(world.remote())
    held.pop()()
    calls = len(world.ssh_calls())
    for _ in range(59):  # 295 s, a watcher pass every 5 s
        clock[0] += 5
        here.reading(world.remote())
    assert held == [] and len(world.ssh_calls()) == calls
    clock[0] += 6
    here.reading(world.remote())
    assert len(held) == 1


def test_a_proof_is_renewed_within_the_hour_and_not_used_after_it(world, clock, monkeypatch):
    world.proven()
    held = []
    monkeypatch.setattr(here, "_spawn", held.append)
    clock[0] += 3400
    assert here.reading(world.remote()).local is not None and held == []
    clock[0] += 199  # 3599 s
    assert here.reading(world.remote()).local is not None and len(held) == 1
    clock[0] += 2
    assert here.reading(world.remote()).local is None
    held.pop()()
    assert here.reading(world.remote()).local is not None


@pytest.mark.parametrize("changed", ["ssh_command", "bash of the record"])
def test_a_changed_ssh_command_or_record_needs_its_own_proof(world, monkeypatch, changed):
    world.proven()
    held = []
    monkeypatch.setattr(here, "_spawn", held.append)
    if changed == "ssh_command":
        other = Remote("localhost", ssh=(str(world.tmp / "ssh"), "-v"))
    else:
        other = world.remote(bash="/bin/bash")
    assert here.reading(other).local is None and len(held) == 1


def test_a_disproved_host_stays_with_ssh_for_the_process(world, clock):
    world.proven()
    here.disprove(world.remote(), "test")
    assert here.reading(world.remote()).local is None
    clock[0] += 100000
    stays(world)
    assert world.ssh_calls() == []


def test_all_module_copies_share_the_proofs_and_the_state_lock(world):
    """A plugin reload imports the package again: a proof or a stop seen by one copy counts for all."""
    from claude_code_sessions import watcher
    name = "hccs_k138_copy"
    try:
        plugin_copy.load(name)
        other_here = importlib.import_module(name + ".here")
        other_watcher = importlib.import_module(name + ".watcher")
        assert other_watcher is not watcher
        assert other_watcher._lock is watcher._lock
        assert other_here._proofs is here._proofs and other_here._lock is here._lock
    finally:
        plugin_copy.evict(name)

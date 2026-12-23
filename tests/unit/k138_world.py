"""The stand-in machine of the k138 tests (reads on `localhost` without ssh, one call per watcher pass).

`World` is this machine with a throwaway home: `remote._account` names that home, a fake `claude` is found
through the home's login profile, and a fake ssh logs every command and runs it with an environment of its
own on the same home. A proof runs directly in the caller (`here._spawn`). Import the fixture `world`.
"""
import asyncio
import json
import shlex

import pytest

from claude_code_sessions import here, remote, watcher
from claude_code_sessions.registry import Entry
from claude_code_sessions.remote import Remote

UUID = "11111111-2222-4333-8444-555555555555"
SPOOL = ".local/state/hermes-claude-code-sessions"

# What the Hermes process may carry that no local call may see.
MARKERS = ("HERMES_HOME", "HERMES_SESSION_KEY", "CLAUDECODE", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CONFIG_DIR",
           "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "HCCS_SOME_OTHER_VARIABLE")


def agent(id="11111111", state="working", status="busy", **more):
    return {"id": id, "sessionId": id + UUID[8:], "cwd": "/x", "kind": "background", "name": "n", "state": state,
            "status": status, "pid": 7, **more}


def script(path, text):
    path.write_text(text)
    path.chmod(0o755)


class World:
    def __init__(self, tmp):
        self.tmp, self.home = tmp, tmp / "home"
        (self.home / "dev").mkdir(parents=True)
        (self.home / "bin").mkdir(parents=True)
        (self.home / SPOOL / "spool").mkdir(parents=True)
        self.agents(agent())
        # hook.sh, if a test writes it, is sourced first: it sees "$@" and may answer or fail
        script(self.home / "bin/claude", '#!/bin/sh\necho "$@" >>"$HOME/claude.log"\n'
               '[ -f "$HOME/hook.sh" ] && . "$HOME/hook.sh"\n'
               'case $1 in agents) cat "$HOME/agents.json";; logs) echo log;; esac\n')
        self.profile()
        self.far = {"HOME": str(self.home), "PATH": "/usr/local/bin:/usr/bin:/bin", "SSH_CLIENT": "1 2 3",
                    "LANG": "C.UTF-8"}
        self.gitbash = str(tmp / "gitbash")
        script(tmp / "gitbash", '#!/bin/bash\nshift; exec /bin/bash -c "$@"\n')
        self.log = tmp / "ssh.log"
        self.log.touch()
        self.write_ssh()

    def profile(self, extra=""):
        """The login profile both ways read."""
        (self.home / ".bash_profile").write_text("echo banner; PATH=$HOME/bin:$PATH; export PATH\n" + extra + "\n")

    def write_ssh(self, before="", prefix="", after=""):
        """`before` runs before the command, `prefix` wraps it, `after` is a pipe for its output."""
        env = " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in self.far.items())
        script(self.tmp / "ssh",
               '#!/bin/bash\nfor c; do :; done\nprintf "%%s\\0" "$c" >>%s\n%s\n%s env -i %s sh -c "$c" %s\n'
               % (shlex.quote(str(self.log)), before, prefix, env, after))

    def agents(self, *items):
        (self.home / "agents.json").write_text(json.dumps(list(items)))

    def hook(self, text):
        (self.home / "hook.sh").write_text(text)

    def ssh_calls(self):
        return self.log.read_text().split("\0")[:-1]

    def request(self, id="req1", uuid=UUID):
        (self.home / SPOOL / "spool" / (id + ".req")).write_text(json.dumps(
            {"session_id": uuid, "tool_name": "Bash", "tool_input": {"command": "ls"}}))

    def remote(self, **more):
        return Remote("localhost", ssh=(str(self.tmp / "ssh"),), **more)

    def proven(self, **more):
        here.reading(self.remote(**more))
        got = here.reading(self.remote(**more))
        assert got.local is not None, "not proven"
        self.log.write_text("")
        return got

    def random_files(self):
        return list((self.home / SPOOL).glob(".here*"))


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setattr(remote, "_account", lambda: (str(w.home), "me", "/bin/bash"))
    monkeypatch.setattr(here, "_spawn", lambda fn: fn())
    for name in MARKERS:
        monkeypatch.setenv(name, "marker-of-the-hermes-process")
    yield w
    assert not w.random_files(), "the random file of a proof was left behind"


@pytest.fixture
def clock(monkeypatch):
    """The clock of the proofs; `clock[0]` is now."""
    now = [1000.0]
    monkeypatch.setattr(here, "_clock", lambda: now[0])
    return now


class State:
    def __init__(self):
        self.d, self.read = {}, []

    def get(self, key, default=None):
        self.read.append(key)
        return json.loads(json.dumps(self.d.get(key, default)))

    def set(self, key, value):
        self.d[key] = value


class Hermes:
    def __init__(self, world):
        self.state, self.woken, self.world = State(), [], world

    def wake(self, origin, text):
        self.woken.append(text)
        return True

    def notify_doubt(self, *args):
        return True

    def ask_model(self, prompt):
        return "doubt: x"

    def ssh_command(self):
        return (str(self.world.tmp / "ssh"),)

    def current_session_key(self):
        return "agent:main:local:dm:4f1c"


def watching(world, followed=False, sessions_s=60):
    """A Hermes that tracks the session 11111111 of the world, and a watcher of `localhost` for it."""
    hermes = Hermes(world)
    entry = Entry(name="a", host="localhost", path="/x", description="d")
    if followed:
        watcher.follow(hermes.state, "localhost", "11111111", entry=entry, session_id=UUID, origin="o")
    else:
        watcher.track(hermes.state, "localhost", "11111111", entry=entry, task="t", origin="o")
    return hermes, watcher.Watcher(hermes, world.remote(), poll_s=0, sessions_s=sessions_s)


def passes(w, n):
    """Run the watcher loop for exactly `n` passes."""
    async def go():
        done, real = [], w._check_messengers
        task = asyncio.ensure_future(w.run())

        async def counted():
            await real()
            done.append(1)
            if len(done) >= n:
                task.cancel()
        w._check_messengers = counted
        await asyncio.wait([task], timeout=30)
        task.cancel()
        w._check_messengers = real
        assert len(done) == n
    asyncio.run(go())

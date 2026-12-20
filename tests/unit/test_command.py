"""The slash command `/claude-sessions` (card k111, point 5 of k100; docs/architecture.md 6.9 "`/claude-sessions`"
and "Eine Datenquelle", docs/hermes-interfaces.md 8f.5, pinned Hermes v1.0.7).

No ssh, no Hermes, no Claude session, no sleeping. `sessions.list_sessions`, `sessions.remote_home` and
`watcher.tracking` are replaced by recording fakes (as tests/unit/test_overview.py does); `remote.run` and
`remote.spawn` are traps, so a command that asked a host by itself fails. The Overview behind the command is the
real one, built with an injected clock and wall clock and put where `overview.for_deps(deps)` finds it.

Decisions of the test writer (not of the maintainer); the worker takes these names:

- Module `claude_code_sessions/command.py`: `NAME = "claude-sessions"`, `ARGS_HINT = "[host]"`,
  `DESCRIPTION` (non-empty text) and `claude_sessions(raw_args, deps) -> str`, the text of the answer.
  `__init__.register` registers it with `ctx.register_command(NAME, handler, description=DESCRIPTION,
  args_hint=ARGS_HINT)`; `handler(raw_args, **context)` binds `deps` and calls `command.claude_sessions`
  (Hermes passes `raw_args` plus only the keywords the handler names, interfaces 8f.5).
- `args_hint` must not start with `<`: Hermes leaves a command with a required argument out of Telegram's menu.
- The text comes from `overview.for_deps(deps).snapshot(host=...)`, the same function as `claude_sessions list`
  and the page: no ssh of its own, and the 5 s reuse is shared (a second call inside it asks no host).
- The answer is English text (a chat line, not a tool result). Layout, one block per host in registry order,
  blocks separated by one blank line:
    * the header line of a block starts at column 0 with the host alias; every other line of the block is
      indented (starts with a space), so a header can always be told from content;
    * a session is one indented line: id, name, state (`blocked (permission prompt)` when `waitingFor` is set),
      age, tracking word (`own` / `followed` / `foreign`), folder, and the entry's name when it has one;
    * age from `ageS`: under 60 s `45s`, under 3600 s `2m` (whole minutes), under 86400 s `3h`, else `1d`;
      no `startedAt` shows `?`; the word `None` never appears;
    * a host without sessions: one indented line `no sessions`;
    * an unreachable host: one indented line with the word `unreachable`, the error text and the time of its last
      good answer as `YYYY-MM-DD HH:MM:SS UTC` (`never` when there was none).
- Session text (name, folder, entry, error) appears verbatim except that every control character (newline,
  carriage return, tab, ...) becomes one space, so it cannot start a fake block or line.
- `raw_args` is stripped; empty means every host. A host alias limits the answer to that host's block (no other
  host is asked). An unknown alias gives ONE line that names it and every known host; a registry without hosts
  gives one line saying `no hosts`. The command never raises (a broken registry file is one line too).
"""
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from claude_code_sessions import remote, sessions, watcher
from claude_code_sessions.remote import Remote
from claude_code_sessions.sessions import SessionError, SessionInfo

REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
  box2:
    search_roots: ["~/dev"]
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: Pflegt die Distribution Alpha
"""
WALL0 = 1796700125.0          # "now": S_A (startedAt 1796700000000) is 125 s old
UUID_A = "6f0c1d2e-3a4b-4c5d-8e9f-0a1b2c3d4e5f"
UUID_X = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"


def info(**fields):
    started = fields.pop("started_at", None)
    made = SessionInfo(**fields)
    made.started_at = started      # set after construction: a package without the field fails the test, not the import
    return made


S_A = info(id="3f9a1c20", session_id=UUID_A, cwd="/srv/dev/alpha", kind="background", name="hermes-alpha-1a2b",
           state="working", status="busy", started_at=1796700000000)
S_OUT = info(id="c07be455", session_id=UUID_X, cwd="/srv/scratch", kind="interactive", name="scratch",
             state="blocked", status="idle", waiting_for="permission prompt", started_at=1796700100000)
S_G = info(id="9d42e8a1", cwd="/srv/dev/gamma", kind="background", name="g", state="working",
           started_at=1796700120000)


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def wall(self):
        return WALL0 + (self.t - 1000.0)


class World:
    def __init__(self):
        self.answers = {"box1": [S_A, S_OUT], "box2": [S_G]}   # host -> list | Exception
        self.asked = {}
        self.tracked = {}                                      # (host, id) -> own | followed
        self.ssh = []


@pytest.fixture
def world(monkeypatch):
    w = World()

    def list_sessions(remote_):
        w.asked[remote_.host] = w.asked.get(remote_.host, 0) + 1
        found = w.answers[remote_.host]
        if isinstance(found, Exception):
            raise found
        return list(found)

    def trap(name):
        def f(*args, **kwargs):
            w.ssh.append(name)
            raise RuntimeError("real ssh attempted through %s" % name)
        return f

    monkeypatch.setattr(sessions, "list_sessions", list_sessions)
    monkeypatch.setattr(sessions, "remote_home", lambda remote_: "/home/tester")
    monkeypatch.setattr(watcher, "tracking", lambda state, host, sid: w.tracked.get((host, sid), "foreign"))
    monkeypatch.setattr(remote, "run", trap("remote.run"))
    monkeypatch.setattr(remote, "spawn", trap("remote.spawn"))
    return w


@pytest.fixture
def setup(tmp_path, world):
    """(command module, deps, clock, world): the Overview of `deps` has the fake clocks."""
    from claude_code_sessions import overview

    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(REGISTRY, encoding="utf-8")
    deps = SimpleNamespace(hermes=SimpleNamespace(state=Store()), registry_path=path,
                           remote=lambda alias: Remote(host=alias))
    clock = Clock()
    overview._overviews[str(path)] = overview.Overview(deps, clock=clock, wall=clock.wall, spawn=lambda fn: None)
    return SimpleNamespace(deps=deps, clock=clock, world=world, overview=overview)


def command_mod():
    import importlib

    return importlib.import_module("claude_code_sessions.command")  # missing module: the tests fail


def ask(setup, raw=""):
    out = command_mod().claude_sessions(raw, setup.deps)
    assert isinstance(out, str), "the command answers text, not %r" % (out,)
    return out


def blocks(text):
    """header line -> the indented lines under it."""
    out, current = {}, None
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            current = line.split()[0]
            assert current not in out, "two blocks for %s" % current
            out[current] = []
        else:
            assert current is not None, "an indented line before any header: %r" % line
            out[current].append(line)
    return out


def line_of(block, needle):
    [found] = [l for l in block if needle in l]
    return found


# --- registration ------------------------------------------------------------------------------


class RecordingCtx:
    """What `register` needs from Hermes' PluginContext; records the command registrations."""
    plugin_id = "claude_code_sessions"

    def __init__(self):
        self.commands = []
        self.unload = []
        self.state = Store()

    def register_command(self, name, handler, description="", args_hint="", argument_mode=None, busy_policy=None):
        self.commands.append(dict(name=name, handler=handler, description=description, args_hint=args_hint))

    def get_config(self, key, default=None):
        return default

    def on_unload(self, callback):
        self.unload.append(callback)

    def __getattr__(self, name):          # register_tool, register_hook, register_skill, register_auxiliary_task ...
        if name.startswith("register_"):
            return lambda *a, **k: None
        raise AttributeError(name)


def test_register_registers_the_command_for_telegram_menu(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    import claude_code_sessions

    ctx = RecordingCtx()
    try:
        claude_code_sessions.register(ctx)
    finally:
        for callback in ctx.unload:        # the HermesHost counts itself as loaded until Hermes unloads it
            callback()

    [cmd] = ctx.commands
    assert cmd["name"] == "claude-sessions"
    assert cmd["description"].strip(), "a command without a description shows nothing in /help and the menus"
    hint = cmd["args_hint"].strip()
    assert hint and not hint.startswith("<"), "an args_hint starting with < keeps it out of Telegram's menu: %r" % hint
    assert callable(cmd["handler"])
    command = command_mod()
    assert (command.NAME, command.ARGS_HINT, command.DESCRIPTION) == (cmd["name"], cmd["args_hint"], cmd["description"])


# --- one block per host ------------------------------------------------------------------------


def test_one_block_per_host_in_registry_order(setup):
    out = ask(setup)
    assert list(blocks(out)) == ["box1", "box2"]


def test_a_session_line_carries_id_name_state_age_tracking_folder_and_entry(setup):
    setup.world.tracked[("box1", S_A.id)] = "own"
    out = blocks(ask(setup))
    alpha = line_of(out["box1"], S_A.id)
    for word in ("hermes-alpha-1a2b", "working", "2m", "own", "/srv/dev/alpha", "alpha"):
        assert word in alpha, (word, alpha)
    assert "None" not in alpha


def test_waiting_for_follows_the_state_and_foreign_and_followed_are_named(setup):
    setup.world.tracked[("box1", S_OUT.id)] = "followed"
    out = blocks(ask(setup))
    blocked = line_of(out["box1"], S_OUT.id)
    assert "blocked (permission prompt)" in blocked
    assert "followed" in blocked and "/srv/scratch" in blocked and "scratch" in blocked
    assert "None" not in blocked          # no entry, nothing printed for it
    assert "foreign" in line_of(out["box2"], S_G.id)


def test_age_steps(setup):
    setup.world.answers["box2"] = [
        info(id="aa000001", cwd="/x", name="n1", state="working", started_at=1796700120000),          # 5 s
        info(id="aa000002", cwd="/x", name="n2", state="working", started_at=1796700125000 - 3 * 3600 * 1000),
        info(id="aa000003", cwd="/x", name="n3", state="working", started_at=1796700125000 - 26 * 3600 * 1000),
        info(id="aa000004", cwd="/x", name="n4", state="working"),                                    # no startedAt
    ]
    box2 = blocks(ask(setup))["box2"]
    assert " 5s" in line_of(box2, "aa000001")
    assert " 3h" in line_of(box2, "aa000002")
    assert " 1d" in line_of(box2, "aa000003")
    no_age = line_of(box2, "aa000004")
    assert "?" in no_age and "None" not in no_age


def test_a_host_without_sessions_says_so(setup):
    setup.world.answers["box2"] = []
    [line] = blocks(ask(setup))["box2"]
    assert "no sessions" in line


def test_an_unreachable_host_is_one_line_with_its_error_and_last_good_time(setup):
    ov = setup.overview.for_deps(setup.deps)
    ov.snapshot(force=True)                                    # box2 answers once: its last good time is "now"
    good = datetime.fromtimestamp(WALL0, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    setup.clock.t += 60
    setup.world.answers["box2"] = SessionError("Permission denied (publickey).")
    out = blocks(ask(setup))
    [line] = out["box2"]
    assert "unreachable" in line and "Permission denied (publickey)." in line and good in line, line
    assert len(out["box1"]) == 2                               # the other host is not held up


def test_an_unreachable_host_without_an_earlier_answer_says_never(setup):
    setup.world.answers["box1"] = SessionError("claude: command not found")
    [line] = blocks(ask(setup))["box1"]
    assert "unreachable" in line and "claude: command not found" in line and "never" in line


# --- the same data source ----------------------------------------------------------------------


def test_it_reads_the_overview_the_page_and_list_share_and_runs_no_ssh_of_its_own(setup):
    ov = setup.overview.for_deps(setup.deps)
    ov.snapshot()                                              # the page / `list` asked both hosts
    assert setup.world.asked == {"box1": 1, "box2": 1}
    out = blocks(ask(setup))                                   # inside the 5 s reuse: no host is asked again
    assert setup.world.asked == {"box1": 1, "box2": 1}
    assert S_A.id in "".join(out["box1"])
    assert setup.world.ssh == []
    setup.clock.t += 6                                         # past the reuse: asked now, once per host
    ask(setup)
    assert setup.world.asked == {"box1": 2, "box2": 2}


def test_a_follow_shows_at_once_on_a_reused_listing(setup):
    ask(setup)
    setup.world.tracked[("box2", S_G.id)] = "followed"
    assert "followed" in line_of(blocks(ask(setup))["box2"], S_G.id)
    assert setup.world.asked["box2"] == 1


# --- the host argument -------------------------------------------------------------------------


def test_a_host_argument_limits_the_answer_and_asks_only_that_host(setup):
    out = blocks(ask(setup, "  box2 \n"))
    assert list(out) == ["box2"]
    assert setup.world.asked == {"box2": 1}


def test_an_unknown_host_is_one_line_naming_the_known_hosts(setup):
    out = ask(setup, "nope")
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) == 1, out
    assert "nope" in out and "box1" in out and "box2" in out
    assert "Traceback" not in out
    assert setup.world.asked == {}


def test_a_registry_without_hosts_is_one_line(setup):
    setup.deps.registry_path.write_text("hosts: {}\n", encoding="utf-8")
    setup.overview._overviews.clear()
    out = ask(setup)
    assert [l for l in out.splitlines() if l.strip()] and "no hosts" in out
    assert len([l for l in out.splitlines() if l.strip()]) == 1


def test_a_broken_registry_file_is_a_line_not_a_traceback(setup):
    setup.deps.registry_path.write_text("hosts: [unclosed\n  - : :\n", encoding="utf-8")
    setup.overview._overviews.clear()
    out = ask(setup)
    assert out.strip() and "Traceback" not in out


# --- session text is content, not structure ----------------------------------------------------


def test_a_newline_in_a_name_cannot_start_a_fake_block(setup):
    evil = "x\nbox2\r\n  fake\tline"
    setup.world.answers["box1"] = [info(id="bb000001", cwd="/srv/evil\nbox1", name=evil, state="working",
                                        started_at=1796700120000)]
    out = ask(setup)
    assert list(blocks(out)) == ["box1", "box2"], out        # no third header, no changed order
    [line] = blocks(out)["box1"]
    assert re.search(r"x box2 +fake line", line) and "/srv/evil box1" in line   # each control character is one space
    assert not re.search(r"[\r\t]", out)


def test_an_error_text_with_a_newline_stays_in_its_line(setup):
    setup.world.answers["box1"] = SessionError("boom\nbox2 is down")
    out = ask(setup)
    assert list(blocks(out)) == ["box1", "box2"]
    [line] = blocks(out)["box1"]
    assert "boom box2 is down" in line

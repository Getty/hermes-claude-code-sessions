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
import inspect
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


NO_PLATFORM = object()   # the handler got no `platform` keyword at all


def ask(setup, raw="", platform=NO_PLATFORM):
    """The answer; `platform` is Hermes' `platform` context keyword (what the surface names itself), left out when
    NO_PLATFORM (Hermes passes no keyword a handler does not name)."""
    command = command_mod()
    if platform is NO_PLATFORM:
        out = command.claude_sessions(raw, setup.deps)
    else:
        assert "platform" in inspect.signature(command.claude_sessions).parameters, (
            "claude_sessions(raw_args, deps, platform=None) takes no `platform` keyword: the surface cannot be told")
        out = command.claude_sessions(raw, setup.deps, platform=platform)
    assert isinstance(out, str), "the command answers text, not %r" % (out,)
    return out


def fenced(text):
    """The inner text of an answer that is ONE fenced code block: the first line opens the fence (a language tag is
    not required), the last line is the closing fence, and no line between them contains a fence."""
    lines = text.splitlines()
    assert len(lines) >= 3, "not a fenced block: %r" % text
    assert lines[0].startswith("```") and "```" not in lines[0][3:], "first line is not an opening fence: %r" % lines[0]
    assert lines[-1] == "```", "last line is not the closing fence: %r" % lines[-1]
    assert [i for i, l in enumerate(lines) if "```" in l] == [0, len(lines) - 1], "a fence inside the block: %r" % text
    return "\n".join(lines[1:-1])


def inner(text):
    """The text without its fence lines when it has them: the older tests below check the layout, not the fence
    (that is the job of the fence tests at the end)."""
    lines = text.splitlines()
    if len(lines) >= 3 and lines[0].startswith("```") and lines[-1] == "```":
        return "\n".join(lines[1:-1])
    return text


def blocks(text):
    """header line -> the indented lines under it."""
    out, current = {}, None
    for line in inner(text).splitlines():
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
    lines = [l for l in inner(out).splitlines() if l.strip()]
    assert len(lines) == 1, out
    assert "nope" in out and "box1" in out and "box2" in out
    assert "Traceback" not in out
    assert setup.world.asked == {}


def test_a_registry_without_hosts_is_one_line(setup):
    setup.deps.registry_path.write_text("hosts: {}\n", encoding="utf-8")
    setup.overview._overviews.clear()
    out = ask(setup)
    assert [l for l in inner(out).splitlines() if l.strip()] and "no hosts" in out
    assert len([l for l in inner(out).splitlines() if l.strip()]) == 1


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


# --- every answer is ONE fenced code block (card k114) -------------------------------------------
#
# Telegram and other Markdown surfaces render `[docs](http://...)` as a link, `![x](http://...)` as an image and
# `*x*` as emphasis. Decision of the main agent (k114): the whole answer is one fenced code block, the text inside
# stays as the lines above describe. A backtick in text that does not come from the plugin (name, folder, entry,
# state, waitingFor, tracking, error, the alias of an unknown host) cannot open or close a fence: the body holds no
# backtick at all (the replacement is the worker's choice and not asserted).

LINK = "[docs](http://example.invalid)"


def test_the_overview_is_one_fenced_block_with_the_unchanged_lines(setup):
    out = ask(setup)
    body = fenced(out)
    assert list(blocks(out)) == ["box1", "box2"]
    assert body.startswith("box1\n"), body                      # the header of the first block is the first inner line
    assert S_A.id in body and "blocked (permission prompt)" in body


def test_link_text_stays_inside_the_fence(setup):
    """A link is made harmless by the fence alone, so it stays as it is (an image tag is the next section's)."""
    setup.world.answers["box1"] = [info(id="dd000001", cwd="/srv/dev/docs", name=LINK, state="working",
                                        started_at=1796700120000)]
    out = ask(setup)
    body = fenced(out)
    assert LINK in body
    lines = out.splitlines()
    assert LINK not in "\n".join([lines[0], lines[-1]])
    assert out.count(LINK) == 1                                   # nothing of it outside the block


# (an entry name cannot hold a backtick: the registry only accepts [A-Za-z0-9._-])
def test_backticks_in_foreign_text_cannot_open_or_close_the_fence(setup, monkeypatch):
    monkeypatch.setattr(watcher, "tracking", lambda state, host, sid: "fo`reign")
    setup.world.answers["box1"] = [
        info(id="ee000001", cwd="/srv/dev/alpha", name="na```me`x", state="blo`cked", waiting_for="per```mission",
             started_at=1796700120000),
        info(id="ee000002", cwd="/srv/``` fold`er", name="n", state="working", started_at=1796700120000)]
    setup.world.answers["box2"] = SessionError("boom ``` and `tick`")
    out = ask(setup)
    body = fenced(out)                      # exactly two fence lines, first and last
    assert "`" not in body, body
    assert "na" in body and "me" in body and "unreachable" in body and "boom" in body   # the text is still there


def test_backticks_in_the_alias_of_an_unknown_host_stay_inside_the_fence(setup):
    body = fenced(ask(setup, "no```pe`x"))
    assert "`" not in body, body
    assert "no" in body and "box1" in body and "box2" in body
    assert len([l for l in body.splitlines() if l.strip()]) == 1


def test_no_hosts_is_a_fenced_block(setup):
    setup.deps.registry_path.write_text("hosts: {}\n", encoding="utf-8")
    setup.overview._overviews.clear()
    body = fenced(ask(setup))
    assert "no hosts" in body and "`" not in body


def test_the_one_line_failure_is_a_fenced_block_without_foreign_backticks(setup, monkeypatch):
    def broken(deps):
        raise RuntimeError("it broke ``` here `x`\nand there")

    monkeypatch.setattr(setup.overview, "for_deps", broken)
    body = fenced(ask(setup))
    assert "it broke" in body and "`" not in body
    assert len([l for l in body.splitlines() if l.strip()]) == 1, body


# --- the form depends on the surface (card k114, revised decision) ---------------------------------------------
#
# Hermes names the surface in the `platform` context keyword of a command handler (docs/hermes-interfaces.md 8f.5):
# the classic CLI passes "cli" (cli.py:1327-1331 at the pin v1.0.7, 364f6582), slash.exec / command.dispatch of
# Desktop and the TUI pass the session's source, "desktop" or "tui" (tui_gateway/methods_tools_plugin_commands.py:
# 29, tui_gateway/session_workdir.py:493-495, tui_gateway/agent_factory.py:32-36), the messaging gateway passes
# `source.platform.value`, "telegram", "slack", "discord", ... (gateway/run_inbound_hooks.py:407). Those three local
# surfaces show a command reply as plain text, so the fence lines would be visible there: plain lines. Every other
# value, an unknown one and a missing keyword too, gets the one fenced block (fail-safe). Choice of the test writer:
# the plugin reads the keyword as `claude_sessions(raw_args, deps, platform=None)`.

LOCAL_PLAIN = ["cli", "tui", "desktop"]
FENCED = ["telegram", "slack", "discord", "some-new-platform", "", None, NO_PLATFORM]


@pytest.mark.parametrize("platform", LOCAL_PLAIN)
def test_the_local_plain_text_surfaces_get_plain_lines_without_a_fence(setup, platform):
    out = ask(setup, platform=platform)
    assert "```" not in out, out
    assert out.splitlines()[0] == "box1", out                      # the first line is the first host's header
    assert list(blocks(out)) == ["box1", "box2"]
    assert S_A.id in out and "blocked (permission prompt)" in out


@pytest.mark.parametrize("platform", LOCAL_PLAIN)
def test_the_one_line_answers_are_plain_on_the_local_surfaces_too(setup, platform):
    unknown = ask(setup, "nope", platform=platform)
    assert "```" not in unknown and "nope" in unknown and "box1" in unknown and "box2" in unknown
    assert len(unknown.splitlines()) == 1, unknown
    setup.deps.registry_path.write_text("hosts: {}\n", encoding="utf-8")
    setup.overview._overviews.clear()
    none = ask(setup, platform=platform)
    assert "```" not in none and "no hosts" in none and len(none.splitlines()) == 1, none


@pytest.mark.parametrize("platform", FENCED, ids=lambda p: "no-platform" if p is NO_PLATFORM else repr(p))
def test_every_other_surface_gets_one_fenced_block_with_the_same_lines(setup, platform):
    out = ask(setup, platform=platform)
    body = fenced(out)
    assert body == ask(setup, platform="cli"), "the fenced body is the plain answer, line for line"


@pytest.mark.parametrize("platform", FENCED, ids=lambda p: "no-platform" if p is NO_PLATFORM else repr(p))
def test_backticks_stay_out_of_the_fence_on_every_fenced_surface(setup, platform):
    setup.world.answers["box1"] = [info(id="ee000001", cwd="/srv/``` fold`er", name="na```me`x", state="working",
                                        started_at=1796700120000)]
    body = fenced(ask(setup, platform=platform))
    assert "`" not in body and "na" in body and "me" in body


def test_the_registered_handler_hands_hermes_platform_to_the_command(tmp_path, monkeypatch):
    """Hermes passes `platform` only to a handler that names it (or takes **kwargs): the handler `register` hands
    to Hermes must carry it on to the command."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    import claude_code_sessions

    command = command_mod()
    seen = []

    def spy(raw_args, deps, platform=None):
        seen.append((raw_args, platform))
        return "answer"

    monkeypatch.setattr(command, "claude_sessions", spy)
    ctx = RecordingCtx()
    try:
        claude_code_sessions.register(ctx)
    finally:
        for callback in ctx.unload:
            callback()
    [cmd] = ctx.commands
    handler = cmd["handler"]
    assert handler("box1", platform="cli", session_id="s", session_key="k", source=None) == "answer"
    assert handler("box2", platform="telegram") == "answer"
    assert seen == [("box1", "cli"), ("box2", "telegram")]


# --- no image tag survives, on any surface -------------------------------------------------------------------------
#
# Hermes' gateway pulls an image tag out of a reply and sends it as an attachment, fences included
# (`extract_images`, gateway/platforms/base.py:2833-2852). The whole answer must hold no match of either pattern;
# how the plugin breaks a tag is its own choice. The patterns are copied from the pin v1.0.7 (364f6582),
# gateway/platforms/base.py:1151-1152; tests/contract/test_command_contract.py runs the pinned ones.

MD_IMAGE_TAG_PATTERN = r'!\[([^\]]*)\]\((https?://[^\s\)]+)\)'
HTML_IMAGE_TAG_PATTERN = r'<img\s+src=["\']?(https?://[^\s"\'<>]+)["\']?\s*/?>\s*(?:</img>)?'
SURFACES = LOCAL_PLAIN + ["telegram", "slack", "discord", NO_PLATFORM]


def image_tags(text):
    return re.findall(MD_IMAGE_TAG_PATTERN, text) + re.findall(HTML_IMAGE_TAG_PATTERN, text)


def at_box1(setup, *sessions):
    setup.world.answers["box1"] = [info(started_at=1796700120000, state="working", **s) for s in sessions]


def _name(setup):
    at_box1(setup, dict(id="ff000001", cwd="/srv/a", name="![x](http://example.invalid/a.png)"))


def _folder(setup):
    at_box1(setup, dict(id="ff000001", cwd="/srv/![x](http://example.invalid/a.png)", name="n"))


def _two_fields(setup):
    at_box1(setup, dict(id="ff000001", cwd="b](http://example.invalid/x.png)", name="![a"))


def _two_lines(setup):
    at_box1(setup, dict(id="ff000001", cwd="/srv/a", name="![a"),
            dict(id="ff000002", cwd="](http://example.invalid/x.png)", name="n"))


def _html_folder(setup):
    at_box1(setup, dict(id="ff000001", cwd="/srv/<img src=http://example.invalid/x.png>", name="n"))


def _html_quoted_name(setup):
    at_box1(setup, dict(id="ff000001", cwd="/srv/a", name='<img src="http://example.invalid/x.png" />'))


def _error_text(setup):
    setup.world.answers["box1"] = SessionError("boom ![x](http://example.invalid/a.png)")


def _entry_less_waiting(setup):
    at_box1(setup, dict(id="ff000001", cwd="/srv/a", name="n", waiting_for="![x](http://example.invalid/a.png)"))


CASES = [_name, _folder, _two_fields, _two_lines, _html_folder, _html_quoted_name, _error_text, _entry_less_waiting]


@pytest.mark.parametrize("platform", SURFACES, ids=lambda p: "no-platform" if p is NO_PLATFORM else repr(p))
@pytest.mark.parametrize("case", CASES, ids=lambda c: c.__name__.strip("_"))
def test_the_answer_holds_no_image_tag_on_any_surface(setup, case, platform):
    case(setup)
    out = ask(setup, platform=platform)
    assert image_tags(out) == [], out
    assert "example.invalid" in out, "the text is still there, only no longer a tag: %r" % out


@pytest.mark.parametrize("platform", SURFACES, ids=lambda p: "no-platform" if p is NO_PLATFORM else repr(p))
def test_an_unknown_host_alias_cannot_carry_an_image_tag(setup, platform):
    out = ask(setup, "![x](http://example.invalid/a.png)", platform=platform)
    assert image_tags(out) == [], out
    assert "example.invalid" in out and "box1" in out


def test_the_image_tag_patterns_are_the_ones_that_match_what_hermes_pulls_out():
    """The copies above match what the pinned `extract_images` matches (a copy that stopped matching would let
    every test of this section pass for nothing)."""
    assert image_tags("![x](http://example.invalid/a.png)")
    assert image_tags("![a  working  2m  foreign  b](http://example.invalid/x.png)")
    assert image_tags("<img src=http://example.invalid/x.png>")
    assert image_tags("[docs](http://example.invalid)") == []

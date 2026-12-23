"""The tools claude_hosts, claude_sessions, claude_inbox (task 13, card k14; rulings T1-T6).

No ssh, no Hermes, no Claude session, no sleeping. Everything that would reach a machine is
monkeypatched on its module with a recording fake: `sessions.list_sessions/start/stop/remove`,
`discovery.discover_commands/scan_projects/probe_messenger`, `permissions.install/answer`,
`transcript.read_result`, `messenger.start_delivery`, and the watcher's
`track/ensure/adopt/inbox/drain/discard`. As a guard, `remote.run`, `remote.spawn` and the `run`
that discovery and permissions import are replaced by a trap: a test that reaches one fails at
teardown. Pure functions stay real: `registry` (a real YAML file under tmp_path),
`sessions.sessions_for/new_session_name`, `transcript.pick_target`, `discovery.find_project`
(it calls the faked `scan_projects`), `judge.decisions/log_decision`.

The HermesHost is a fake with `state` and `current_session_key()`; it has no `spawn`, so a tool
that tried to start background work itself (instead of `watcher.ensure`) fails.

Decisions of the test writer (not of the maintainer); the worker takes these names:
- `tools.TOOLSET == "claude_code_sessions"`; `tools.SCHEMAS` maps each tool name to the schema
  given to `ctx.register_tool` (`name`, `description`, `parameters` with `action` required and an
  `enum` of exactly the actions of T3-T5).
- `tools.Deps(hermes=..., registry_path=..., remote=...)`: `hermes` is the HermesHost,
  `registry_path` the registry file, `remote` a callable `alias -> remote.Remote`.
- Entry points `tools.claude_hosts(args, deps)`, `tools.claude_sessions(args, deps)`,
  `tools.claude_inbox(args, deps)`, each returning JSON text of a dict with `status`. The thin
  Hermes handler in `__init__.py` binds `deps` and passes Hermes' `args` through.
- `HermesHost.current_session_key() -> str` (T2): the conversation's key, "" when unbound.
- tools calls every module function through its module (`from . import discovery, judge,
  messenger, permissions, registry, sessions, transcript, watcher`), as the watcher does.
- New in the watcher for k14: `watcher.discard(state, ids)` removes the open events with these
  ids (unknown ids ignored). `claude_inbox list` reads with `inbox` and discards what is not a
  doubt; `answer` discards the doubt it answered. (`drain` would take the doubts too.)
- Result keys: hosts list -> `hosts` (dicts with `alias`) and `entries` (dicts with `name`,
  `path`); add -> `suggestions` (dicts with `path`); scan -> `suggestions`; accept_entries ->
  `saved` (names) and `rejected` (dicts with `name`, `error`); sessions list -> `hosts` (one dict
  per host with `host` and either `sessions` (dicts with `id`, `entry`) or `error`); start ->
  `id`, `name`, `host`, `path`; send/result ambiguous -> `sessions` (dicts with `id`, `name`,
  `state`); send replied -> `reply` (the reply's text); result -> `replies`; open -> `host`,
  `path`, ambiguous -> `matches` (dicts with `host`, `path`); inbox list -> `events`;
  permissions -> `decisions`; every error and rejection -> `error` (text).
- `confirm` counts only as the boolean `true`.
- `claude_inbox answer` takes `id` (event id or request id), `decision` (`allow`|`deny`) and an
  optional `message`; an id that matches no open doubt is `not_found`.
- T14 (task-13-rulings.md): a `replied` result whose delivery carries an error also has `note`;
  checked as "the error's text is in `note`", so the worker may put words around it.

Card k76 (the test writer's choices; the worker takes these names; Windows hosts, docs/architecture.md 7.2):
- `claude_hosts add` calls `discovery.detect_os(remote)` first (right after the confirm and the registry
  check, before `discover_commands`), with the remote of `deps.remote(alias)`; the answer has `.os` and
  `.bash` (`discovery.HostOs`). The host is saved with `os`/`bash`, and every later step of the add
  (`discover_commands`, `permissions.install`, `probe_messenger`, `scan_projects`) gets the Remote with
  that os/bash. `discovery.GitForWindowsMissing` (or any error the tools already turn into a result)
  becomes `status: error` with its text; nothing is saved then.
- `tools.remote_factory(hermes) -> Callable[[str], Remote]` is what `Deps.remote` is in the plugin
  (`__init__._register_tools` uses it): it reads the registry file at `hermes.registry_path` on every
  call and builds `Remote(host=alias, ssh=hermes.ssh_command(), os=host.os, bash=host.bash)`; a host not
  in the file (the add before it is saved) is posix.

Card k26 (the test writer's choices; the worker takes these names):
- `sessions.read_logs(remote, id) -> str` (`claude logs <id>`; faked here as `Env.logs[id]`, default
  clean) is what `start` reads after the session came up. A session whose logs satisfy
  `sessions.looks_stuck_on_mcp_dialog` makes the start result carry `warning` (text): it mentions
  "MCP" and names the folder, says the session hangs at the new-MCP-servers dialog and
  to stop it and start it again (the plugin then asks for the servers); it never tells the user to open the
  folder interactively (k54, k68). `status` stays `ok` (the session is started and
  tracked); the result has no `warning` key when the logs are clean or cannot be read (a failing
  `read_logs` never turns a started session into an error). The test fake answers at once: any
  waiting for the dialog to show up must be injectable or zero in tests (no sleeping).
"""
from __future__ import annotations

import importlib
import inspect
import json
import re
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from claude_code_sessions import discovery, judge, messenger, permissions, registry, remote, sessions, transcript
from claude_code_sessions.discovery import ProjectCandidate
from claude_code_sessions.judge import Verdict
from claude_code_sessions.messenger import Delivery, Reply
from claude_code_sessions.permissions import HookError, NotPending, PermissionRequest
from claude_code_sessions.registry import Entry
from claude_code_sessions.remote import Remote, RemoteError
from claude_code_sessions.sessions import SessionError, SessionInfo, StartError
from claude_code_sessions.transcript import TranscriptError

try:  # k68: new module; until it exists the tests that need it fail on what they find, the old ones run
    claude_config = importlib.import_module("claude_code_sessions.claude_config")
except ImportError:
    claude_config = None

ASKED = {"basis": "interpreted", "user_words": "Mach die Tests gruen"}  # k69: every send and answer names its basis
ASKED_ARGS = (ASKED["basis"], ASKED["user_words"])


def provenance():
    """k69: new module; until it exists the tests that need it fail on what they find."""
    return importlib.import_module("claude_code_sessions.provenance")


SESSION_ID = "20261211_101500_ab12cd"  # k50: the session_id Hermes gives hook and handler (not the session key)
# k50: the actions the confirmation gate stands in front of (docs/architecture.md 11)
CONFIRMING = {"claude_hosts": ("add", "accept_entries"), "claude_sessions": ("start", "stop", "remove")}
KEY = "agent:main:local:dm:4f1c"  # neutral session key of the calling conversation
HOOK_SETTINGS = "/srv/state/hermes-claude-code-sessions/hook-settings.json"
STARTED = "4d925968"
TOOL_DEADLINE_S = 420  # Hermes' tool deadline at the pin (docs/hermes-interfaces.md section 6)

REGISTRY = """\
# hand-written comment stays
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude, claude_with_minimax]
    default_command: claude
    messenger_command: claude
  box2:
    search_roots: ["~/dev"]
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: Pflegt die Distribution Alpha
  beta:
    host: box1
    path: /srv/dev/beta
    description: Baut die Seite Beta
    command: claude_with_minimax
    permission_mode: acceptEdits
    model: haiku
  gamma:
    host: box2
    path: /srv/dev/gamma
    description: Raeumt das Labor auf
    permission_mode: bypassPermissions
settings:
  reply_wait_s: 7
  messenger_timeout_s: 90
"""

UUID_A = "6f0c1d2e-3a4b-4c5d-8e9f-0a1b2c3d4e5f"
UUID_B = "7a1b2c3d-4e5f-4a6b-9c7d-8e9f0a1b2c3d"
UUID_X = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"
S_A = SessionInfo(id="3f9a1c20", session_id=UUID_A, cwd="/srv/dev/alpha", kind="background",
                  name="hermes-alpha-1a2b", state="working", status="busy")
S_B = SessionInfo(id="9d42e8a1", session_id=UUID_B, cwd="/srv/dev/alpha/", kind="background",
                  name="hermes-alpha-3c4d", state="done")
S_OUT = SessionInfo(id="c07be455", session_id=UUID_X, cwd="/srv/scratch", kind="interactive",
                    name="scratch", state="blocked", status="idle", waiting_for="permission prompt")

DOUBT = {"id": "ev-1", "kind": "doubt", "host": "box1", "session": S_A.id, "text": "Bash: rm -rf build",
         "at": "2026-12-08T10:00:00+00:00", "request_id": "req-7", "tool_name": "Bash",
         "tool_input": {"command": "rm -rf build"}}
FINISHED = {"id": "ev-2", "kind": "finished", "host": "box1", "session": S_A.id, "text": "alpha ist fertig",
            "at": "2026-12-08T10:01:00+00:00"}
REPLIED = {"id": "ev-3", "kind": "reply", "host": "box1", "session": S_B.id, "text": "Tests sind gruen",
           "at": "2026-12-08T10:02:00+00:00"}

ACTIONS = {
    "claude_hosts": {"list", "add", "scan", "accept_entries"},
    "claude_sessions": {"list", "status", "start", "send", "result", "stop", "remove", "open", "follow", "unfollow"},
    "claude_inbox": {"list", "permissions", "answer"},
}


class WouldAct(BaseException):
    """Raised by a fake that acts (starts, stops, removes, writes on a host) while `Env.dry` is set."""


ACTING = {"sessions.start", "sessions.stop", "sessions.remove", "claude_config.trust_folder",
          "claude_config.record_mcp_choice", "permissions.install"}


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class FakeHermes:
    """HermesHost as the tools use it. No spawn: background work goes through watcher.ensure."""

    def __init__(self, key=KEY):
        self.state = Store()
        self.key = key

    def current_session_key(self):
        return self.key


class FakeHandle:
    def __init__(self, delivery):
        self.delivery = delivery
        self.waits = []
        self.closed = False

    def wait(self, seconds):
        self.waits.append(seconds)
        return self.delivery

    def close(self):
        self.closed = True
        return self.delivery or Delivery(sent=False, reply=None, idle=False, error="closed")


class Env:
    def __init__(self, tools, path):
        self.tools = tools
        self.path = path
        self.hermes = FakeHermes()
        self.dry = False               # k50: `call` first asks without confirm; acting then is a sign nothing asks
        self.session_id = SESSION_ID   # k50: the conversation Hermes names to hook and handler
        self.log = []            # (name, args, kwargs) in call order
        self.ssh = []            # real ssh attempts (must stay empty)
        self.lookups = []        # k156: host calls that are no `claude` command, answered as failed
        self.raises = {}         # fake name -> exception it raises
        self.sessions = {"box1": [], "box2": []}
        self.commands = {"box1": ["claude", "claude_with_minimax"], "box2": ["claude"]}
        self.projects = {}
        self.replies = ["erste Antwort", "letzte Antwort"]
        self.logs = {}           # short id -> what `claude logs` prints (default: normal output)
        self.delivery = None     # what the messenger handle's wait() returns
        self.handles = []
        self.events = []         # the open events behind the faked watcher.inbox
        self.spool = []          # k55: the PermissionRequests the faked permissions.pending lists
        # k68: what the host says before a start. Reads are kept in `reads` (name, host, path, len(log)
        # at that moment), not in `log`: asking is harmless, so `log == []` still means "nothing was
        # started, nothing written".
        self.trusted = {}        # folder -> bool (default: trusted)
        self.pending = {}        # folder -> names of project MCP servers waiting for approval (default: none)
        self.host_home = "/home/tester"
        self.start_errors = []   # exceptions the next sessions.start calls raise, one per call
        self.reads = []
        self.detects = []        # k76: host aliases discovery.detect_os was asked about (not in `log`)
        self.shell_probes = []   # k43: aliases discovery.check_login_shell was asked about (not in `log`)
        self.shell_error = {}    # k43: alias -> message the probe fails with (LoginShellError)
        self.detected = {}       # alias -> HostOs-like (os, bash) or an exception to raise (default: posix)
        self.deps = tools.Deps(hermes=self.hermes, registry_path=path, remote=lambda alias: Remote(host=alias))

    def call(self, tool, **args):
        """The handler as Hermes reaches it. A call with `confirm: true` on a gated action first passes the gate
        the way Hermes does (k50): the unconfirmed call before it leaves the real preview (what the dialog shows),
        the `pre_tool_call` hook approves it and leaves the approval mark. (An action that needs no yes gets a
        preview of the test's own, as a model that confirms anyway would.) `call_ungated` is the handler alone."""
        if args.get("confirm") is True and args.get("action") in CONFIRMING.get(tool, ()):
            plain = {k: v for k, v in args.items() if k not in ("confirm", "mcp_servers")}
            n_log, n_reads = len(self.log), len(self.reads)
            self.dry = True
            try:
                first = self.call_ungated(tool, **plain)
            except WouldAct:
                first = None    # nothing asks for a yes here: the handler would have acted
            finally:
                self.dry = False
            del self.log[n_log:], self.reads[n_reads:]   # asking is not part of what the test checks
            if first is None:
                gate = importlib.import_module("claude_code_sessions.confirm_gate")
                gate.store_preview(self.session_id, tool, args, "Vorschau (vom Test abgelegt)")
            elif first["status"] != "confirm_needed":
                return first
            self.pass_the_gate(tool, args)
        return self.call_ungated(tool, **args)

    def pass_the_gate(self, tool, args):
        """The hook of a confirming call; its approval is what Hermes' dialog would be shown."""
        gate = importlib.import_module("claude_code_sessions.confirm_gate")  # missing module: the tests fail
        verdict = gate.pre_tool_call(tool_name=tool, args=dict(args), session_id=self.session_id,
                                     tool_call_id="call_test")
        assert verdict and verdict["action"] == "approve", "the gate did not approve %s: %s" % (args, verdict)
        return verdict

    def call_ungated(self, tool, **args):
        out = getattr(self.tools, tool)(args, self.deps, session_id=self.session_id)
        assert isinstance(out, str), "handler must return JSON text, got %r" % (out,)
        payload = json.loads(out)
        assert isinstance(payload, dict) and "status" in payload, payload
        return payload

    def record(self, name, args, kwargs):
        if self.dry and name in ACTING:
            raise WouldAct(name)
        self.log.append((name, args, kwargs))
        exc = self.raises.get(name)
        if exc is not None:
            raise exc

    def calls(self, name):
        return [(a, k) for n, a, k in self.log if n == name]

    def names(self):
        return [n for n, _a, _k in self.log]


@pytest.fixture
def env(tmp_path, monkeypatch):
    tools = importlib.import_module("claude_code_sessions.tools")  # missing module: the tests fail
    watcher = importlib.import_module("claude_code_sessions.watcher")
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(REGISTRY, encoding="utf-8")
    e = Env(tools, path)

    def trap(name):
        def f(*args, **kwargs):
            e.ssh.append(name)
            raise RuntimeError("real ssh attempted through %s" % name)
        return f

    # k156: an entry whose path matches no session's cwd as text may ask the host what the path really is.
    # Such a call fails here, which leaves everything as the text says; a `claude` call stays a trap.
    def run(on, argv, *args, **kwargs):
        if argv[0] == "claude":
            return trap("remote.run")()
        e.lookups.append(list(argv))
        return remote.Completed(1, "", "no such folder (test fake)")

    monkeypatch.setattr(remote, "run", run)
    monkeypatch.setattr(remote, "spawn", trap("remote.spawn"))
    monkeypatch.setattr(discovery, "run", trap("discovery.run"))
    monkeypatch.setattr(permissions, "run", trap("permissions.run"))
    if claude_config is not None:
        monkeypatch.setattr(claude_config, "run", trap("claude_config.run"), raising=False)

    def list_sessions(remote):
        e.record("sessions.list_sessions", (remote,), {})
        found = e.sessions.get(remote.host, [])
        if isinstance(found, Exception):
            raise found
        return list(found)

    def start(remote, entry, prompt, *, command, permission_mode, name, hook_settings, append_system_prompt=None):
        e.record("sessions.start", (remote, entry, prompt),
                 dict(command=command, permission_mode=permission_mode, name=name, hook_settings=hook_settings,
                      append_system_prompt=append_system_prompt))
        if e.start_errors:
            raise e.start_errors.pop(0)
        return STARTED

    def is_trusted(remote, path):
        e.reads.append(("is_trusted", remote.host, path, len(e.log)))
        if "claude_config.is_trusted" in e.raises:
            raise e.raises["claude_config.is_trusted"]
        return e.trusted.get(path, True)

    def check_trust(remote, path):
        return is_trusted(remote, path), path

    def pending_mcp_servers(remote, path):
        e.reads.append(("pending_mcp_servers", remote.host, path, len(e.log)))
        if "claude_config.pending_mcp_servers" in e.raises:
            raise e.raises["claude_config.pending_mcp_servers"]
        return list(e.pending.get(path, []))

    def trust_folder(remote, path, expect=None):
        e.record("claude_config.trust_folder", (remote, path), {} if expect is None else {"expect": expect})
        e.trusted[path] = True

    def record_mcp_choice(remote, path, enable, disable):
        e.record("claude_config.record_mcp_choice", (remote, path), dict(enable=list(enable), disable=list(disable)))

    def remote_home_default(remote):
        e.reads.append(("remote_home", remote.host, None, len(e.log)))
        return e.host_home

    def read_logs(remote, id):
        e.record("sessions.read_logs", (remote, id), {})
        return e.logs.get(id, "\x1b[2J> Working on the task...\n")

    def stop(remote, id):
        e.record("sessions.stop", (remote, id), {})

    def remove(remote, id):
        e.record("sessions.remove", (remote, id), {})

    def discover_commands(remote):
        e.record("discovery.discover_commands", (remote,), {})
        return list(e.commands.get(remote.host, []))

    def scan_projects(remote, roots, max_depth=3):
        e.record("discovery.scan_projects", (remote, roots), {})
        return list(e.projects.get(remote.host, []))

    def detect_os(remote):
        e.detects.append(remote.host)
        found = e.detected.get(remote.host)
        if isinstance(found, Exception):
            raise found
        return found if found is not None else SimpleNamespace(os="posix", bash=None)

    def check_login_shell(remote):
        e.shell_probes.append((remote.host, len(e.log)))
        if remote.host in e.shell_error:
            raise discovery.LoginShellError(e.shell_error[remote.host])

    def probe_messenger(remote, command):
        e.record("discovery.probe_messenger", (remote, command), {})
        return True

    def install(remote):
        e.record("permissions.install", (remote,), {})
        return HOOK_SETTINGS

    def answer(remote, id, behavior, message="", updated_input=None):
        e.record("permissions.answer", (remote, id, behavior, message), dict(updated_input=updated_input))

    def pending(remote):  # k55: read at answer time; a read, so it stays out of `log`
        e.reads.append(("pending", remote.host, None, len(e.log)))
        return list(e.spool)

    def read_result(remote, session, n=3):
        e.record("transcript.read_result", (remote, session), {})
        return list(e.replies)

    def start_delivery(remote, target, message, *, command, timeout_s):
        e.record("messenger.start_delivery", (remote, target, message), dict(command=command, timeout_s=timeout_s))
        handle = FakeHandle(e.delivery)
        e.handles.append(handle)
        return handle

    def track(state, host, session_id, *, entry, task, origin):
        e.record("watcher.track", (state, host, session_id), dict(entry=entry, task=task, origin=origin))

    def ensure(hermes, remote):
        e.record("watcher.ensure", (hermes, remote), {})
        done = Future()
        done.set_result(None)
        return done

    def adopt(hermes, handle, *, host, target_session_id, origin):
        e.record("watcher.adopt", (hermes, handle), dict(host=host, target_session_id=target_session_id, origin=origin))

    def inbox(state):
        return [dict(ev) for ev in e.events]

    def drain(state):
        out = [dict(ev) for ev in e.events]
        e.events.clear()
        return out

    def discard(state, ids):
        ids = set(ids)
        e.record("watcher.discard", (state, ids), {})
        e.events[:] = [ev for ev in e.events if ev["id"] not in ids]

    for module, name, fake in [
        (sessions, "list_sessions", list_sessions), (sessions, "start", start), (sessions, "stop", stop),
        (sessions, "remove", remove), (discovery, "discover_commands", discover_commands),
        (discovery, "scan_projects", scan_projects), (discovery, "probe_messenger", probe_messenger),
        (permissions, "install", install), (permissions, "answer", answer),
        (permissions, "pending", pending),
        (transcript, "read_result", read_result), (messenger, "start_delivery", start_delivery),
        (watcher, "track", track), (watcher, "ensure", ensure), (watcher, "adopt", adopt),
        (watcher, "inbox", inbox), (watcher, "drain", drain),
    ]:
        monkeypatch.setattr(module, name, fake)
    monkeypatch.setattr(discovery, "detect_os", detect_os, raising=False)  # k76: new
    monkeypatch.setattr(discovery, "check_login_shell", check_login_shell, raising=False)  # k43: new
    # discard is new in k14; its presence in the real module is checked by test_watcher_offers_discard
    monkeypatch.setattr(watcher, "discard", discard, raising=False)
    # k68: the host side of the trust and MCP dialogs (claude_config is new; the tests that need it fail)
    if claude_config is not None:
        for name, fake in [("is_trusted", is_trusted), ("pending_mcp_servers", pending_mcp_servers),
                           ("trust_folder", trust_folder), ("record_mcp_choice", record_mcp_choice),
                           ("check_trust", check_trust)]:
            monkeypatch.setattr(claude_config, name, fake, raising=False)
    monkeypatch.setattr(sessions, "remote_home", remote_home_default, raising=False)
    # read_logs is new in k26
    monkeypatch.setattr(sessions, "read_logs", read_logs, raising=False)
    # T10: the per-process cache of the hosts' homes starts empty in every test
    monkeypatch.setattr(tools, "_homes", {}, raising=False)

    yield e
    assert e.ssh == [], "a tool reached a machine past the fakes: %s" % e.ssh


def file_unchanged(e):
    return e.path.read_text(encoding="utf-8") == REGISTRY


# --- schemas -------------------------------------------------------------------------------


def test_schemas_name_toolset_and_actions():
    tools = importlib.import_module("claude_code_sessions.tools")
    assert tools.TOOLSET == "claude_code_sessions"
    assert set(tools.SCHEMAS) == set(ACTIONS)
    for name, schema in tools.SCHEMAS.items():
        assert schema["name"] == name
        assert isinstance(schema.get("description"), str) and schema["description"].strip()
        params = schema["parameters"]
        assert params["type"] == "object"
        assert "action" in params["required"]
        assert set(params["properties"]["action"]["enum"]) == ACTIONS[name], name


def test_watcher_offers_discard():
    watcher = importlib.import_module("claude_code_sessions.watcher")
    assert callable(getattr(watcher, "discard", None)), "watcher.discard(state, ids) is missing"
    assert list(inspect.signature(watcher.discard).parameters)[:2] == ["state", "ids"]


# --- claude_hosts --------------------------------------------------------------------------


def test_hosts_list_reads_file_without_ssh(env):
    out = env.call("claude_hosts", action="list")
    assert out["status"] == "ok"
    assert {h["alias"] for h in out["hosts"]} == {"box1", "box2"}
    entries = {en["name"]: en for en in out["entries"]}
    assert set(entries) == {"alpha", "beta", "gamma"}
    assert entries["alpha"]["path"] == "/srv/dev/alpha"
    assert env.log == []


def test_hosts_list_without_file_is_empty_and_creates_nothing(env, tmp_path):
    env.deps = env.tools.Deps(hermes=env.hermes, registry_path=tmp_path / "none.yaml",
                              remote=lambda alias: Remote(host=alias))
    out = env.call("claude_hosts", action="list")
    assert (out["status"], out["hosts"], out["entries"]) == ("ok", [], [])
    assert not (tmp_path / "none.yaml").exists()


@pytest.mark.parametrize("confirm", [None, False])
def test_add_without_confirm_does_nothing(env, tmp_path, confirm):
    path = tmp_path / "fresh.yaml"
    env.deps = env.tools.Deps(hermes=env.hermes, registry_path=path, remote=lambda alias: Remote(host=alias))
    args = {"action": "add", "host": "box3"}
    if confirm is not None:
        args["confirm"] = confirm
    out = env.call("claude_hosts", **args)
    assert out["status"] == "confirm_needed"
    assert "box3" in json.dumps(out)
    assert env.log == [], "add without confirm touched the machine: %s" % env.names()
    assert not path.exists(), "add without confirm wrote the registry file"


def test_add_with_confirm_saves_host_and_suggests(env):
    env.commands["box3"] = ["claude", "claude_with_minimax"]
    env.projects["box3"] = [ProjectCandidate(path="/srv/dev/delta", claude_md_head="# Delta\nEin Projekt")]
    out = env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "ok", out
    saved = registry.load(env.path)
    assert saved.hosts["box3"].commands == ["claude", "claude_with_minimax"]
    assert "hand-written comment stays" in env.path.read_text(encoding="utf-8")
    assert [s["path"] for s in out["suggestions"]] == ["/srv/dev/delta"]
    assert set(saved.entries) == {"alpha", "beta", "gamma"}, "suggestions must not be saved"
    for name in ("discovery.discover_commands", "permissions.install", "discovery.probe_messenger",
                 "discovery.scan_projects"):
        [(args, _kw)] = env.calls(name)
        assert args[0].host == "box3", name
    assert env.calls("discovery.probe_messenger")[0][0][1] == "claude"


def test_add_probes_the_login_shell_of_a_posix_host_after_the_os_probe_and_before_anything_else(env):
    """k43: the probe is asked once, for this host, before commands are discovered and before anything is written."""
    env.commands["box3"] = ["claude"]
    out = env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "ok", out
    assert env.shell_probes == [("box3", 0)], "asked once, before the first acting call: %s" % env.shell_probes
    assert env.detects == ["box3"]


@pytest.mark.parametrize("probe_says", [
    "The login shell changes the command line (e.g. fish, tcsh); set bash, zsh or sh for this user.",
    "bash was not found on box3; every command runs there as bash -lc, so bash must be installed.",
], ids=["bent-echo-or-tcsh", "no-bash"])
def test_add_refuses_a_host_whose_shell_probe_fails_and_changes_nothing(env, probe_says):
    """k43: the text of the probe's failure is the error; nothing is discovered, installed or saved."""
    env.commands["box3"] = ["claude"]
    env.shell_error["box3"] = probe_says
    out = env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "error", out
    assert probe_says in out["error"]
    assert env.log == [], "the host was worked on after a failed shell probe: %s" % env.names()
    assert file_unchanged(env)


def test_add_on_a_windows_host_sends_no_shell_probe(env):
    """k43: the probe is a POSIX thing; Windows goes through its own bootstrap."""
    env.commands["box3"] = ["claude"]
    env.detected["box3"] = SimpleNamespace(os="windows", bash=r"C:\Program Files\Git\bin\bash.exe")
    out = env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "ok", out
    assert env.detects == ["box3"]
    assert env.shell_probes == [], "a Windows host got the POSIX shell probe"


def test_add_without_claude_is_error(env):
    env.commands["box3"] = []
    out = env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "error"
    assert "Claude Code is missing on box3" in out["error"]
    assert env.calls("permissions.install") == []
    assert file_unchanged(env)


def test_scan_known_host_suggests_without_saving(env):
    env.projects["box2"] = [ProjectCandidate(path="/srv/dev/epsilon", claude_md_head="# Epsilon")]
    out = env.call("claude_hosts", action="scan", host="box2")
    assert out["status"] == "ok"
    assert [s["path"] for s in out["suggestions"]] == ["/srv/dev/epsilon"]
    [(args, _kw)] = env.calls("discovery.scan_projects")
    assert (args[0].host, args[1]) == ("box2", ["~/dev"])
    assert file_unchanged(env)


def test_scan_unknown_host_is_not_found(env):
    out = env.call("claude_hosts", action="scan", host="box9")
    assert out["status"] == "not_found"
    assert env.log == []


NEW_ENTRIES = [
    {"name": "delta", "host": "box1", "path": "/srv/dev/delta", "description": "Pflegt Delta"},
    {"name": "omega", "host": "box2", "path": "/srv/dev/omega", "description": "Pflegt Omega",
     "command": "claude_with_minimax"},  # box1 has it, box2 does not
]


@pytest.mark.parametrize("confirm", [None, False])
def test_accept_entries_without_confirm_does_nothing(env, confirm):
    args = {"action": "accept_entries", "entries": NEW_ENTRIES}
    if confirm is not None:
        args["confirm"] = confirm
    out = env.call("claude_hosts", **args)
    assert out["status"] == "confirm_needed"
    assert "delta" in json.dumps(out) and "omega" in json.dumps(out)
    assert file_unchanged(env)
    assert env.log == []


def test_accept_entries_rejects_command_outside_allowlist(env):
    out = env.call("claude_hosts", action="accept_entries", entries=NEW_ENTRIES, confirm=True)
    saved = registry.load(env.path)
    assert "delta" in saved.entries and saved.entries["delta"].path == "/srv/dev/delta"
    assert "omega" not in saved.entries
    assert out["saved"] == ["delta"]
    assert [r["name"] for r in out["rejected"]] == ["omega"]
    assert out["rejected"][0]["error"]


# --- claude_sessions: start ----------------------------------------------------------------


@pytest.mark.parametrize("how", [
    {"entry": "alpha", "command": "claude_with_other"},   # a valid starter name, but not on box1
    {"entry": "gamma", "command": "claude_with_minimax", "confirm": True},  # on box1, not on box2
    {"host": "box2", "path": "/srv/dev/zeta", "command": "claude_with_minimax"},
    {"entry": "alpha", "command": "claude; rm -rf ~"},
])
def test_command_outside_allowlist_rejected(env, how):
    out = env.call("claude_sessions", action="start", prompt="Mach die Tests gruen", **how)
    assert out["status"] == "rejected", out
    assert out["error"]
    for name in ("permissions.install", "sessions.start", "watcher.track", "watcher.ensure"):
        assert env.calls(name) == [], "%s called for a command outside the allow list" % name


@pytest.mark.parametrize("how", [
    {"entry": "alpha", "permission_mode": "bypassPermissions"},
    {"entry": "gamma"},  # the entry itself is configured with bypassPermissions
])
def test_start_bypass_needs_confirm(env, how):
    out = env.call("claude_sessions", action="start", prompt="Raeum auf", **how)
    assert out["status"] == "confirm_needed", out
    assert "bypassPermissions" in json.dumps(out)
    assert env.log == [], "start in bypassPermissions without confirm did: %s" % env.names()

    out = env.call("claude_sessions", action="start", prompt="Raeum auf", confirm=True, **how)
    assert out["status"] == "ok", out
    [(_args, kw)] = env.calls("sessions.start")
    assert kw["permission_mode"] == "bypassPermissions"


def test_start_tracks_and_ensures_with_origin(env):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="Mach die Tests gruen")
    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("sessions.start")
    remote_, entry, prompt = args
    assert remote_.host == "box1"
    assert (entry.name, entry.path) == ("alpha", "/srv/dev/alpha")
    assert prompt == provenance().with_start_note("Mach die Tests gruen")  # k69; the task below stays the plain prompt
    assert kw["append_system_prompt"] == provenance().SYSTEM_NOTE  # k69 V6: the long note rides in the system prompt
    assert kw["command"] == "claude"
    assert kw["permission_mode"] == "auto"
    assert kw["hook_settings"] == HOOK_SETTINGS
    assert kw["name"].startswith("hermes-alpha-")
    assert (out["id"], out["name"], out["host"], out["path"]) == (STARTED, kw["name"], "box1", "/srv/dev/alpha")

    [(targs, tkw)] = env.calls("watcher.track")
    assert targs[0] is env.hermes.state
    assert targs[1:] == ("box1", STARTED)
    assert (tkw["entry"].name, tkw["task"], tkw["origin"]) == ("alpha", "Mach die Tests gruen", KEY)
    [(eargs, _ekw)] = env.calls("watcher.ensure")
    assert eargs[0] is env.hermes and eargs[1].host == "box1"
    names = env.names()
    assert names.index("permissions.install") < names.index("sessions.start") < names.index("watcher.track") \
        < names.index("watcher.ensure"), names


# The screens are real recordings of Claude Code 2.1.339 (k26): tests/unit/fixtures/mcp-dialog-one.raw
# (one new server) and mcp-dialog-many.raw (several), see tests/unit/test_sessions.py.
FIXTURES = Path(__file__).resolve().parent / "fixtures"
MCP_ONE = (FIXTURES / "mcp-dialog-one.raw").read_bytes().decode("utf-8")
MCP_MANY = (FIXTURES / "mcp-dialog-many.raw").read_bytes().decode("utf-8")
CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


@pytest.mark.parametrize("logs", [MCP_ONE, MCP_MANY, CSI.sub("", MCP_ONE), CSI.sub("", MCP_MANY)],
                         ids=["one", "many", "one_escapes_removed", "many_escapes_removed"])
def test_start_reports_a_session_stuck_on_the_mcp_dialog(env, logs):
    env.logs[STARTED] = logs
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="Mach die Tests gruen")
    assert out["status"] == "ok", out
    assert out["id"] == STARTED
    warning = out.get("warning")
    assert isinstance(warning, str) and "MCP" in warning, "the stuck session is not reported: %s" % out
    low = warning.lower()
    assert "/srv/dev/alpha" in warning, "the warning names no folder: %s" % warning
    assert "dialog" in low and "stop" in low and "again" in low, warning
    assert "interactive" not in low, "k54: no advice to open the folder by hand: %s" % warning
    [(args, _kw)] = env.calls("sessions.read_logs")
    assert (args[0].host, args[1]) == ("box1", STARTED)
    assert len(env.calls("watcher.track")) == 1, "a stuck session is still tracked"


@pytest.mark.parametrize("logs", [
    '\x1b[2J> a session hangs on the "7 new MCP servers found in this project" dialog\n\u25cf Reading file 1\n  Edit(a.py)\n',
    '> a session hangs on the "New MCP server found in this project: alpha" dialog\n\u25cf Reading file 1\n',
    MCP_ONE + "\x1b[2J\u25cf Hello!\n> ready\n",
    MCP_MANY + "\x1b[2J\u25cf Hello!\n> ready\n",
    "\x1b[2J> Claude, say what is up\nNo new MCP servers found.\n" + "\u25cf Reading file\n" * 40,
], ids=["prompt_quote_then_output", "single_quote_then_output", "one_answered", "many_answered",
    "prose_then_output"])
def test_start_with_the_phrase_in_prompt_or_prose_has_no_warning(env, logs):
    """k26 ruling (main's choice): the dialog counts only as the last screen of the logs."""
    env.logs[STARTED] = logs
    out = env.call("claude_sessions", action="start", entry="alpha",
                   prompt='Fix the check for the "7 new MCP servers found in this project" dialog')
    assert out["status"] == "ok" and "warning" not in out, out
    assert len(env.calls("sessions.read_logs")) == 1


def test_start_with_normal_logs_has_no_warning(env):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="Mach die Tests gruen")
    assert out["status"] == "ok" and "warning" not in out, out


def test_start_survives_unreadable_logs(env):
    env.sessions["box1"] = [HEALTHY]  # k82: the host lists it; unreadable logs alone say nothing
    env.raises["sessions.read_logs"] = SessionError("claude logs 4d925968 failed on box1: gone")
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="Mach die Tests gruen")
    assert out["status"] == "ok" and out["id"] == STARTED and "warning" not in out, out
    assert len(env.calls("watcher.track")) == 1


# --- k68: start answers the trust and project-MCP dialogs of the host after the user's yes ----
#
# Decisions of the test writer (the worker takes these names; the card's interface is the source):
# - `claude_config.is_trusted(remote, path) -> bool` and `claude_config.pending_mcp_servers(remote,
#   path) -> list[str]` are called before anything is started or written, for the entry's folder
#   (a `~/` path expanded with the host's home, from `sessions.remote_home`); both are faked here.
#   The fakes keep their calls in `env.reads` (name, host, path, position in `env.log`), not in
#   `env.log`: `env.log == []` keeps meaning "nothing was started, nothing was written".
# - `claude_config.trust_folder(remote, path)` and `claude_config.record_mcp_choice(remote, path,
#   enable, disable)` are the writes; they are recorded in `env.log`.
# - confirm_needed carries `host`, `path`, `trust` (bool), `mcp_servers` (list of names) and
#   `description`; the existing bypassPermissions confirm is the same answer, naming everything.
# - Texts of the plugin are English; here the tests look for the
#   names of things (server, host, command), not for words.

MCP_PENDING = ["k68dummy", "web.docs"]
ALPHA = "/srv/dev/alpha"
WRITES = ("claude_config.trust_folder", "claude_config.record_mcp_choice")
NOT_LOGGED_IN_LOGS = "\x1b[2J\x1b[1mNot logged in\x1b[0m \u00b7 Please run /login\n"
BYPASS_STDERR = ("--bg with bypassPermissions requires accepting the disclaimer first. "
                 "Run claude --dangerously-skip-permissions interactively once.")
UNTRUSTED_STDERR = "Workspace not trusted. Run `claude` in /srv/dev/alpha once and accept the trust prompt, then retry."


def test_claude_config_module_is_there():
    assert claude_config is not None, "claude_code_sessions.claude_config is missing"
    for name in ("parse_pending_mcp", "pending_mcp_servers", "trusted_in", "with_trust", "merge_mcp_choice",
                 "is_trusted", "trust_folder", "record_mcp_choice"):
        assert callable(getattr(claude_config, name, None)), "claude_config.%s is missing" % name


def test_start_in_a_trusted_folder_without_servers_asks_nothing_and_checks_first(env):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los")
    assert out["status"] == "ok", out
    assert env.calls("claude_config.trust_folder") == [] and env.calls("claude_config.record_mcp_choice") == []
    asked = {(n, h, p) for n, h, p, _pos in env.reads}
    assert ("is_trusted", "box1", ALPHA) in asked and ("pending_mcp_servers", "box1", ALPHA) in asked, env.reads
    first_start = env.names().index("sessions.start")
    assert all(pos <= first_start for n, _h, _p, pos in env.reads if n != "remote_home"), \
        "the host was asked after the session was started: %s" % env.reads


@pytest.mark.parametrize("trusted, pending", [(False, []), (True, MCP_PENDING), (False, MCP_PENDING)],
                         ids=["untrusted", "servers_pending", "both"])
def test_start_asks_before_trusting_or_approving(env, trusted, pending):
    env.trusted[ALPHA] = trusted
    env.pending[ALPHA] = list(pending)

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los")

    assert out["status"] == "confirm_needed", out
    assert out["host"] == "box1" and out["path"] == ALPHA
    assert out["trust"] is (not trusted)
    assert out["mcp_servers"] == pending
    assert isinstance(out["description"], str) and out["description"].strip()
    for name in pending:
        assert name in out["description"], "the description does not name the server %s: %s" % (name, out)
    assert env.log == [], "nothing may be started or written before the yes: %s" % env.names()


@pytest.mark.parametrize("confirm", ["yes", "true", 1, [True]])
def test_start_trust_confirm_counts_only_as_boolean_true(env, confirm):
    env.trusted[ALPHA] = False
    env.pending[ALPHA] = list(MCP_PENDING)
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=confirm)
    assert out["status"] == "confirm_needed", out
    assert env.log == [], env.names()


def test_start_confirmed_in_an_untrusted_folder_trusts_it_and_starts(env):
    env.trusted[ALPHA] = False

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)

    assert out["status"] == "ok" and out["id"] == STARTED, out
    [(args, _kw)] = env.calls("claude_config.trust_folder")
    assert (args[0].host, args[1]) == ("box1", ALPHA)
    assert env.calls("claude_config.record_mcp_choice") == []
    names = env.names()
    assert names.index("claude_config.trust_folder") < names.index("sessions.start")
    assert names.index("sessions.start") < names.index("watcher.track")


def test_start_confirmed_with_pending_servers_enables_them_and_starts(env):
    env.pending[ALPHA] = list(MCP_PENDING)

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True,
                   mcp_servers=list(MCP_PENDING))

    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("claude_config.record_mcp_choice")
    assert (args[0].host, args[1]) == ("box1", ALPHA)
    assert (kw["enable"], kw["disable"]) == (MCP_PENDING, [])
    assert env.calls("claude_config.trust_folder") == [], "the folder was trusted already"
    names = env.names()
    assert names.index("claude_config.record_mcp_choice") < names.index("sessions.start")


def test_start_confirmed_with_mcp_disable_disables_the_pending_servers(env):
    env.pending[ALPHA] = list(MCP_PENDING)

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True, mcp="disable",
                   mcp_servers=list(MCP_PENDING))

    assert out["status"] == "ok", out
    [(_args, kw)] = env.calls("claude_config.record_mcp_choice")
    assert (kw["enable"], kw["disable"]) == ([], MCP_PENDING)


def test_start_confirmed_with_mcp_enable_is_the_default_choice(env):
    env.pending[ALPHA] = list(MCP_PENDING)
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True, mcp="enable",
                   mcp_servers=list(MCP_PENDING))
    assert out["status"] == "ok", out
    [(_args, kw)] = env.calls("claude_config.record_mcp_choice")
    assert (kw["enable"], kw["disable"]) == (MCP_PENDING, [])


def test_start_confirmed_untrusted_with_servers_does_both_then_starts_once(env):
    env.trusted[ALPHA] = False
    env.pending[ALPHA] = list(MCP_PENDING)

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True,
                   mcp_servers=list(MCP_PENDING))

    assert out["status"] == "ok", out
    names = env.names()
    assert len(env.calls("claude_config.trust_folder")) == 1 and len(env.calls("claude_config.record_mcp_choice")) == 1
    assert max(names.index("claude_config.trust_folder"), names.index("claude_config.record_mcp_choice")) \
        < names.index("sessions.start")
    assert len(env.calls("sessions.start")) == 1


def test_start_confirmed_but_nothing_to_answer_writes_nothing(env):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)
    assert out["status"] == "ok", out
    for name in WRITES:
        assert env.calls(name) == [], name


def test_start_trust_and_mcp_check_use_the_entry_of_the_other_host(env):
    env.trusted["/srv/dev/zeta"] = False
    out = env.call("claude_sessions", action="start", host="box2", path="/srv/dev/zeta", prompt="los")
    assert out["status"] == "confirm_needed" and (out["host"], out["path"]) == ("box2", "/srv/dev/zeta"), out
    assert ("is_trusted", "box2", "/srv/dev/zeta") in {(n, h, p) for n, h, p, _ in env.reads}


@pytest.mark.parametrize("failing", ["claude_config.is_trusted", "claude_config.pending_mcp_servers"])
def test_start_with_an_unreadable_host_state_is_an_error_and_starts_nothing(env, failing):
    env.raises[failing] = SessionError("claude mcp list failed on box1: boom")
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)
    assert out["status"] == "error" and "boom" in out["error"], out
    assert env.log == [], env.names()


# the one confirmation of bypassPermissions and of trust / MCP

def test_start_bypass_and_trust_and_servers_are_one_confirmation(env):
    env.trusted["/srv/dev/gamma"] = False
    env.pending["/srv/dev/gamma"] = list(MCP_PENDING)

    out = env.call("claude_sessions", action="start", entry="gamma", prompt="los")

    assert out["status"] == "confirm_needed", out
    text = json.dumps(out)
    assert "bypassPermissions" in text and "box2" in text and "/srv/dev/gamma" in text
    assert out["trust"] is True and out["mcp_servers"] == MCP_PENDING
    assert all(name in out["description"] for name in MCP_PENDING)
    assert env.log == []

    out = env.call("claude_sessions", action="start", entry="gamma", prompt="los", confirm=True,
                   mcp_servers=out["mcp_servers"])

    assert out["status"] == "ok", out
    assert len(env.calls("claude_config.trust_folder")) == 1 and len(env.calls("claude_config.record_mcp_choice")) == 1
    [(_args, kw)] = env.calls("sessions.start")
    assert kw["permission_mode"] == "bypassPermissions"


def test_start_bypass_alone_does_not_ask_for_trust_or_servers(env):
    out = env.call("claude_sessions", action="start", entry="gamma", prompt="los")
    assert out["status"] == "confirm_needed" and "bypassPermissions" in json.dumps(out), out
    assert not out.get("trust") and not out.get("mcp_servers"), out


# the home folder is never trusted

@pytest.mark.parametrize("path", ["/home/tester", "/home/tester/"])
@pytest.mark.parametrize("confirm", [False, True])
def test_start_in_the_hosts_home_is_rejected(env, path, confirm):
    env.trusted[path] = False
    out = env.call("claude_sessions", action="start", host="box2", path=path, prompt="los", confirm=confirm)
    assert out["status"] == "rejected", out
    assert "home" in out["error"].lower(), out
    assert env.log == [], env.names()


def test_start_in_a_tilde_entry_expands_the_home_and_a_bare_tilde_is_rejected(env):
    env.host_home = "/home/u"
    env.path.write_text(REGISTRY.replace(
        "settings:\n", "  deep:\n    host: box1\n    path: ~/dev/deep\n    description: Im Home\n"
        "settings:\n"), encoding="utf-8")
    env.trusted["/home/u/dev/deep"] = False

    out = env.call("claude_sessions", action="start", entry="deep", prompt="los")
    assert out["status"] == "confirm_needed", out
    assert ("is_trusted", "box1", "/home/u/dev/deep") in {(n, h, p) for n, h, p, _ in env.reads}, env.reads

    # a bare `~` cannot be a registry entry (YAML reads it as null); it reaches `start` only as host + path
    reads_before = len(env.reads)
    out = env.call("claude_sessions", action="start", host="box1", path="~", prompt="los", confirm=True)
    assert out["status"] == "rejected", out
    assert env.log == [], "a rejected bare ~ must start nothing"
    assert len(env.reads) == reads_before, "a rejected bare ~ must read nothing: %s" % env.reads[reads_before:]


# a start that still fails, and failures the plugin must explain

def test_start_untrusted_after_the_trust_write_trusts_and_starts_once_more(env):
    env.trusted[ALPHA] = False
    env.start_errors = [StartError("untrusted", UNTRUSTED_STDERR)]

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)

    assert out["status"] == "ok" and out["id"] == STARTED, out
    assert len(env.calls("claude_config.trust_folder")) == 2
    assert len(env.calls("sessions.start")) == 2
    assert len(env.calls("watcher.track")) == 1


def test_start_untrusted_twice_is_an_error_without_a_third_try(env):
    env.trusted[ALPHA] = False
    env.start_errors = [StartError("untrusted", UNTRUSTED_STDERR), StartError("untrusted", UNTRUSTED_STDERR)]

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)

    assert out["status"] == "error" and "Workspace not trusted" in out["error"], out
    assert len(env.calls("claude_config.trust_folder")) == 2
    assert len(env.calls("sessions.start")) == 2
    assert env.calls("watcher.track") == []


def test_start_refused_as_untrusted_without_a_write_does_not_claim_the_trust_was_recorded(env):
    """k149: the plugin took the folder for trusted and wrote nothing; Claude Code refuses it anyway."""
    env.start_errors = [StartError("untrusted", UNTRUSTED_STDERR)]

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)

    assert out["status"] == "error" and "Workspace not trusted" in out["error"] and ALPHA in out["error"], out
    assert env.calls("claude_config.trust_folder") == [], "a trust nobody was asked for"
    assert len(env.calls("sessions.start")) == 1, env.names()
    assert not re.search(r"trust\s+((is|was|has been)\s+)?(already\s+)?recorded", out["error"]), out


def test_start_with_a_failed_start_does_not_retry(env):
    env.start_errors = [StartError("failed", "claude exited 1: unknown option")]
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)
    assert out["status"] == "error" and "unknown option" in out["error"], out
    assert len(env.calls("sessions.start")) == 1
    assert env.calls("claude_config.trust_folder") == []


def test_start_bypass_disclaimer_names_the_one_time_step_and_writes_nothing(env):
    env.start_errors = [StartError("bypass_disclaimer", BYPASS_STDERR)]

    out = env.call("claude_sessions", action="start", entry="gamma", prompt="los", confirm=True)

    assert out["status"] == "error", out
    assert "claude --dangerously-skip-permissions" in out["error"], out
    assert "box2" in out["error"], "the text must name the host"
    assert len(env.calls("sessions.start")) == 1, "the disclaimer is not retried"
    for name in WRITES:
        assert env.calls(name) == [], "%s: the plugin writes nothing for the disclaimer" % name
    assert env.calls("watcher.track") == []


def test_start_reports_a_claude_that_is_not_logged_in(env):
    env.logs[STARTED] = NOT_LOGGED_IN_LOGS

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los")

    assert out["status"] == "ok" and out["id"] == STARTED, out
    warning = out.get("warning")
    assert isinstance(warning, str), "a session that is not logged in is not reported: %s" % out
    assert "not logged in" in warning.lower() and "box1" in warning, warning
    assert len(env.calls("watcher.track")) == 1


def test_start_not_logged_in_is_not_reported_for_normal_logs(env):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los")
    assert "warning" not in out, out


def test_schema_of_start_offers_mcp_enable_or_disable():
    tools = importlib.import_module("claude_code_sessions.tools")
    props = tools.SCHEMAS["claude_sessions"]["parameters"]["properties"]
    assert "mcp" in props, "claude_sessions has no `mcp` argument"
    assert props["mcp"]["enum"] == ["enable", "disable"]
    assert "confirm" in props


def test_schema_of_start_takes_the_confirmed_servers_as_a_list_of_names():
    tools = importlib.import_module("claude_code_sessions.tools")
    props = tools.SCHEMAS["claude_sessions"]["parameters"]["properties"]
    assert "mcp_servers" in props, "claude_sessions has no `mcp_servers` argument"
    assert props["mcp_servers"]["type"] == "array"
    assert props["mcp_servers"]["items"]["type"] == "string"


@pytest.mark.parametrize("how, command, mode", [
    ({"entry": "alpha"}, "claude", "auto"),                                    # host default, default mode
    ({"entry": "beta"}, "claude_with_minimax", "acceptEdits"),                 # from the entry
    ({"entry": "beta", "command": "claude", "permission_mode": "plan"}, "claude", "plan"),  # parameters win
])
def test_start_command_and_mode_precedence(env, how, command, mode):
    out = env.call("claude_sessions", action="start", prompt="los", **how)
    assert out["status"] == "ok", out
    [(_args, kw)] = env.calls("sessions.start")
    assert (kw["command"], kw["permission_mode"]) == (command, mode)


def test_start_host_path_uses_temporary_entry_not_saved(env):
    out = env.call("claude_sessions", action="start", host="box2", path="/srv/dev/zeta", prompt="Schau dich um")
    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("sessions.start")
    assert args[0].host == "box2"
    assert (args[1].host, args[1].path) == ("box2", "/srv/dev/zeta")
    assert kw["command"] == "claude"
    assert (out["host"], out["path"]) == ("box2", "/srv/dev/zeta")
    assert env.calls("watcher.track")[0][0][1] == "box2"
    assert file_unchanged(env), "a temporary entry was written to the registry"


@pytest.mark.parametrize("how", [{"entry": "nope"}, {"host": "box9", "path": "/srv/dev/zeta"}])
def test_start_unknown_entry_or_host_not_found(env, how):
    out = env.call("claude_sessions", action="start", prompt="los", **how)
    assert out["status"] == "not_found", out
    assert env.log == []


# --- claude_sessions: send -----------------------------------------------------------------


def test_send_without_session_starts_nothing(env):
    env.sessions["box1"] = [S_OUT]  # something runs on the host, but not in alpha's folder
    out = env.call("claude_sessions", action="send", entry="alpha", message="Wie weit bist du?", **ASKED)
    assert out["status"] == "no_session", out
    assert env.names() == ["sessions.list_sessions"], "send without a session did more: %s" % env.names()


def test_send_several_sessions_without_choice_is_ambiguous(env):
    env.sessions["box1"] = [S_A, S_B, S_OUT]
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert out["status"] == "ambiguous", out
    assert [(s["id"], s["name"], s["state"]) for s in out["sessions"]] == [
        (S_A.id, S_A.name, S_A.state), (S_B.id, S_B.name, S_B.state)]
    assert env.calls("messenger.start_delivery") == []


def test_send_prefers_id_over_same_name(env):
    """k9: pick_target returns the first session whose id, name or session_id matches; a session
    named like another's id comes first here, and the id must win."""
    named_like_b = replace(S_A, name=S_B.id)
    env.sessions["box1"] = [named_like_b, S_B]
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", session=S_B.id, **ASKED)
    assert out["status"] in ("sent", "replied", "not_sent"), out
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert args[1] == S_B.name, "sent to %r, not to the session with id %s" % (args[1], S_B.id)


@pytest.mark.parametrize("session, expect", [
    ("", "ambiguous"),          # k9: an empty choice is no choice; never pick_target(wanted="")
    ("00000000", "not_found"),
    (S_B.name, S_B),
    (UUID_B, S_B),
])
def test_send_session_choice(env, session, expect):
    env.sessions["box1"] = [S_A, S_B]
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", session=session, **ASKED)
    if isinstance(expect, str):
        assert out["status"] == expect, out
        assert env.calls("messenger.start_delivery") == []
    else:
        [(args, _kw)] = env.calls("messenger.start_delivery")
        assert args[1] == expect.name


def test_send_reply_returns_replied(env):
    env.sessions["box1"] = [S_A]
    env.delivery = Delivery(sent=True, reply=Reply(name=S_A.name, body="Tests sind gruen", msg_id="m1"),
                            idle=False, error=None)
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert out["status"] == "replied", out
    assert out["reply"] == "Tests sind gruen"
    [(args, kw)] = env.calls("messenger.start_delivery")
    assert (args[0].host, args[1], args[2]) == ("box1", S_A.name, provenance().framed(*ASKED_ARGS, "Stand?"))
    assert kw == {"command": "claude", "timeout_s": 90}  # messenger_command, settings.messenger_timeout_s
    assert env.handles[0].waits == [7]                    # settings.reply_wait_s
    assert env.calls("watcher.adopt") == []


def test_send_not_confirmed_returns_not_sent(env):
    env.sessions["box1"] = [S_A]
    env.delivery = Delivery(sent=False, reply=None, idle=False, error="SendMessage to hermes-alpha-1a2b failed")
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert out["status"] == "not_sent", out
    assert "SendMessage" in out["error"]
    assert env.calls("watcher.adopt") == []


def test_send_reply_with_messenger_error_carries_note(env):
    """T14: since k20 a delivery can carry an error beside a reply (the messenger's other
    SendMessage calls); the replied result passes it on in `note`."""
    env.sessions["box1"] = [S_A]
    error = 'the messenger made other SendMessage calls, to: "other-session-9f3b"'
    env.delivery = Delivery(sent=True, reply=Reply(name=S_A.name, body="Tests sind gruen", msg_id="m1"),
                            idle=False, error=error)
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert out["status"] == "replied", out
    assert out["reply"] == "Tests sind gruen"
    assert error in out.get("note", ""), "the messenger's error is not passed on: %r" % (out,)


def test_send_hands_open_messenger_to_adopt(env):
    env.sessions["box1"] = [S_A]
    env.delivery = None  # still open after the short wait
    out = env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert out["status"] == "sent", out
    [handle] = env.handles
    [(args, kw)] = env.calls("watcher.adopt")
    assert args[0] is env.hermes and args[1] is handle
    assert kw == {"host": "box1", "target_session_id": S_A.id, "origin": KEY}
    assert not handle.closed, "the adopted messenger was closed"
    [(eargs, _)] = env.calls("watcher.ensure")
    assert eargs[0] is env.hermes and eargs[1].host == "box1"
    names = env.names()
    assert names.index("watcher.adopt") < names.index("watcher.ensure"), names


def test_send_reply_wait_stays_below_tool_deadline(env):
    env.path.write_text(REGISTRY.replace("reply_wait_s: 7", "reply_wait_s: 1000"), encoding="utf-8")
    env.sessions["box1"] = [S_A]
    env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    [waited] = env.handles[0].waits
    assert 0 < waited < TOOL_DEADLINE_S


# --- claude_sessions: list, result, stop, remove, open -------------------------------------


def test_sessions_list_maps_entries_and_reports_unreachable_host(env):
    env.sessions["box1"] = [S_A, S_OUT]
    env.sessions["box2"] = RemoteError("box2", "unreachable", "no route")
    out = env.call("claude_sessions", action="list")
    assert out["status"] == "ok", out
    rows = {row["host"]: row for row in out["hosts"]}
    assert set(rows) == {"box1", "box2"}
    found = {s["id"]: s for s in rows["box1"]["sessions"]}
    assert found[S_A.id]["entry"] == "alpha"
    assert found[S_OUT.id]["entry"] is None, "a session outside every entry must be shown, unassigned"
    assert "box2" in rows["box2"]["error"]


def test_sessions_list_for_one_host_asks_only_that_host(env):
    env.sessions["box2"] = RemoteError("box2", "unreachable")
    out = env.call("claude_sessions", action="list", host="box1")
    assert out["status"] == "ok"
    assert [a[0].host for a, _k in env.calls("sessions.list_sessions")] == ["box1"]


def test_result_reads_last_replies(env):
    env.sessions["box1"] = [S_A, S_B]
    out = env.call("claude_sessions", action="result", entry="alpha", session=S_B.id)
    assert out["status"] == "ok", out
    assert out["replies"] == ["erste Antwort", "letzte Antwort"]
    [(args, _kw)] = env.calls("transcript.read_result")
    assert args[0].host == "box1" and args[1] == S_B


def test_result_without_session_is_no_session(env):
    out = env.call("claude_sessions", action="result", entry="alpha")
    assert out["status"] == "no_session"
    assert env.calls("transcript.read_result") == []


def track_record(env, host, short_id, path="/srv/dev/alpha", working=True):
    """A session Hermes tracks on `host`, put into the watcher state (the tools only read it)."""
    from claude_code_sessions import watcher
    all_tracked = env.hermes.state.get(watcher._SESSIONS_KEY, None) or {}
    all_tracked.setdefault(host, {})[short_id] = {
        "entry": {"name": "alpha", "host": host, "path": path, "description": "d"},
        "task": "t", "origin": "", "session_id": None, "working": working}
    env.hermes.state.set(watcher._SESSIONS_KEY, all_tracked)


def test_stop_needs_no_confirm(env):
    track_record(env, "box1", S_A.id)  # k39: a session Hermes tracks is stopped without asking
    out = env.call("claude_sessions", action="stop", host="box1", session=S_A.id)
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("sessions.stop")
    assert (args[0].host, args[1]) == ("box1", S_A.id)


def test_remove_needs_confirm(env):
    out = env.call("claude_sessions", action="remove", host="box1", session=S_A.id)
    assert out["status"] == "confirm_needed", out
    assert "Worktree" in json.dumps(out, ensure_ascii=False) or "worktree" in json.dumps(out)
    assert env.calls("sessions.remove") == []

    out = env.call("claude_sessions", action="remove", host="box1", session=S_A.id, confirm=True)
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("sessions.remove")
    assert (args[0].host, args[1]) == ("box1", S_A.id)


@pytest.mark.parametrize("handle", ["name", "uuid"])
@pytest.mark.parametrize("action", ["stop", "remove"])
def test_stop_and_remove_resolve_name_or_uuid_to_short_id(env, action, handle):
    """k14 finding 3: the machine gets the short id, never the name or UUID the caller gave."""
    env.sessions["box1"] = [S_A, S_B]
    wanted = {"name": S_A.name, "uuid": S_A.session_id}[handle]
    out = env.call("claude_sessions", action=action, host="box1", session=wanted, confirm=True)
    assert out["status"] == "ok", out
    assert out["id"] == S_A.id
    [(args, _kw)] = env.calls("sessions." + action)
    assert (args[0].host, args[1]) == ("box1", S_A.id), "the machine was given %r, not the short id" % (args[1],)


@pytest.mark.parametrize("action", ["stop", "remove"])
def test_stop_and_remove_unknown_name_is_not_found_and_touches_nothing(env, action):
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action=action, host="box1", session="no-such-session", confirm=True)
    assert out["status"] == "not_found", out
    assert env.calls("sessions.stop") == [] and env.calls("sessions.remove") == []


# --- k39 (S4): stop asks for a session Hermes did not start; remove shows which session goes ---


def stopped_or_removed(env):
    return env.calls("sessions.stop") + env.calls("sessions.remove")


@pytest.mark.parametrize("working", [True, False])
def test_stop_of_a_tracked_session_needs_no_confirm(env, working):
    env.sessions["box1"] = [S_A]
    track_record(env, "box1", S_A.id, working=working)

    out = env.call("claude_sessions", action="stop", host="box1", session=S_A.id)

    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("sessions.stop")
    assert (args[0].host, args[1]) == ("box1", S_A.id)


def test_stop_of_a_tracked_session_by_entry_needs_no_confirm(env):
    env.sessions["box1"] = [S_A]
    track_record(env, "box1", S_A.id)

    out = env.call("claude_sessions", action="stop", entry="alpha")

    assert out["status"] == "ok", out
    assert [a[1] for a, _k in env.calls("sessions.stop")] == [S_A.id]


def test_a_record_on_another_host_does_not_make_a_session_tracked(env):
    env.sessions["box1"] = [S_A]
    track_record(env, "box2", S_A.id)

    out = env.call("claude_sessions", action="stop", host="box1", session=S_A.id)

    assert out["status"] == "confirm_needed", out
    assert stopped_or_removed(env) == []


def test_stop_of_an_untracked_session_without_confirm_shows_it_and_stops_nothing(env):
    env.sessions["box1"] = [S_OUT]

    out = env.call("claude_sessions", action="stop", host="box1", session=S_OUT.id)

    assert out["status"] == "confirm_needed", out
    assert (out["host"], out["id"], out["name"], out["cwd"]) == ("box1", S_OUT.id, S_OUT.name, S_OUT.cwd)
    assert isinstance(out["description"], str) and out["description"]
    assert stopped_or_removed(env) == [], "claude stop ran without the confirm"


def test_stop_of_an_untracked_session_by_entry_asks_too(env):
    env.sessions["box1"] = [S_A]

    out = env.call("claude_sessions", action="stop", entry="alpha")

    assert out["status"] == "confirm_needed", out
    assert out["id"] == S_A.id and out["cwd"] == S_A.cwd
    assert stopped_or_removed(env) == []


@pytest.mark.parametrize("handle", ["name", "uuid"])
def test_stop_of_an_untracked_session_by_name_or_uuid_asks_with_the_short_id(env, handle):
    env.sessions["box1"] = [S_OUT]
    wanted = {"name": S_OUT.name, "uuid": S_OUT.session_id}[handle]

    out = env.call("claude_sessions", action="stop", host="box1", session=wanted)

    assert out["status"] == "confirm_needed", out
    assert out["id"] == S_OUT.id and out["name"] == S_OUT.name
    assert stopped_or_removed(env) == []


def test_stop_of_an_untracked_session_with_confirm_stops_it(env):
    env.sessions["box1"] = [S_OUT]

    out = env.call("claude_sessions", action="stop", host="box1", session=S_OUT.id, confirm=True)

    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("sessions.stop")
    assert (args[0].host, args[1]) == ("box1", S_OUT.id)


@pytest.mark.parametrize("confirm", ["yes", 1, "true"])
def test_stop_of_an_untracked_session_with_a_look_alike_confirm_stops_nothing(env, confirm):
    env.sessions["box1"] = [S_OUT]

    out = env.call("claude_sessions", action="stop", host="box1", session=S_OUT.id, confirm=confirm)

    assert out["status"] == "confirm_needed", out
    assert env.calls("sessions.stop") == []


def test_stop_of_an_untracked_session_the_host_does_not_list_is_not_found(env):
    env.sessions["box1"] = [S_A]

    out = env.call("claude_sessions", action="stop", host="box1", session="deadbeef")

    assert out["status"] == "not_found", out
    assert env.calls("sessions.stop") == []


def test_remove_without_confirm_names_the_session_from_the_listing(env):
    env.sessions["box1"] = [S_OUT]

    out = env.call("claude_sessions", action="remove", host="box1", session=S_OUT.id)

    assert out["status"] == "confirm_needed", out
    assert (out["host"], out["id"], out["name"], out["cwd"]) == ("box1", S_OUT.id, S_OUT.name, S_OUT.cwd)
    assert "worktree" in json.dumps(out).lower()
    assert env.calls("sessions.remove") == []


def test_remove_of_a_tracked_session_still_needs_confirm(env):
    env.sessions["box1"] = [S_A]
    track_record(env, "box1", S_A.id)

    out = env.call("claude_sessions", action="remove", host="box1", session=S_A.id)

    assert out["status"] == "confirm_needed", out
    assert (out["id"], out["name"], out["cwd"]) == (S_A.id, S_A.name, S_A.cwd)
    assert env.calls("sessions.remove") == []


def test_remove_of_an_unlisted_tracked_session_takes_cwd_from_the_entry(env):
    env.sessions["box1"] = []  # stopped: no longer listed (k27)
    track_record(env, "box1", S_A.id, path="/srv/dev/alpha")

    out = env.call("claude_sessions", action="remove", host="box1", session=S_A.id)

    assert out["status"] == "confirm_needed", out
    assert (out["host"], out["id"], out["name"], out["cwd"]) == ("box1", S_A.id, None, "/srv/dev/alpha")
    assert env.calls("sessions.remove") == []


def test_remove_of_an_unlisted_untracked_session_is_no_error(env):
    env.sessions["box1"] = []

    out = env.call("claude_sessions", action="remove", host="box1", session="deadbeef")

    assert out["status"] == "confirm_needed", out
    assert (out["host"], out["id"], out["name"], out["cwd"]) == ("box1", "deadbeef", None, None)
    assert env.calls("sessions.remove") == []

    again = env.call("claude_sessions", action="remove", host="box1", session="deadbeef", confirm=True)
    assert again["status"] == "ok", again
    assert [a[1] for a, _k in env.calls("sessions.remove")] == ["deadbeef"]


# k14 finding 2: only the boolean True confirms; truthy look-alikes do not.
NOT_TRUE = ["yes", 1, "true"]


@pytest.mark.parametrize("confirm", NOT_TRUE)
def test_add_with_truthy_confirm_does_nothing(env, tmp_path, confirm):
    path = tmp_path / "fresh.yaml"
    env.deps = env.tools.Deps(hermes=env.hermes, registry_path=path, remote=lambda alias: Remote(host=alias))
    out = env.call("claude_hosts", action="add", host="box3", confirm=confirm)
    assert out["status"] == "confirm_needed", out
    assert env.log == [], "add with confirm=%r touched the machine: %s" % (confirm, env.names())
    assert not path.exists(), "add with confirm=%r wrote the registry file" % (confirm,)


@pytest.mark.parametrize("confirm", NOT_TRUE)
def test_accept_entries_with_truthy_confirm_does_nothing(env, confirm):
    out = env.call("claude_hosts", action="accept_entries", entries=NEW_ENTRIES, confirm=confirm)
    assert out["status"] == "confirm_needed", out
    assert file_unchanged(env), "accept_entries with confirm=%r wrote the registry" % (confirm,)
    assert env.log == []


@pytest.mark.parametrize("confirm", NOT_TRUE)
def test_start_bypass_with_truthy_confirm_does_not_start(env, confirm):
    out = env.call("claude_sessions", action="start", prompt="Raeum auf", entry="gamma", confirm=confirm)
    assert out["status"] == "confirm_needed", out
    assert env.log == [], "start in bypassPermissions with confirm=%r did: %s" % (confirm, env.names())


@pytest.mark.parametrize("confirm", NOT_TRUE)
def test_remove_with_truthy_confirm_removes_nothing(env, confirm):
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action="remove", host="box1", session=S_A.id, confirm=confirm)
    assert out["status"] == "confirm_needed", out
    assert env.calls("sessions.remove") == [], "remove with confirm=%r removed the session" % (confirm,)


def test_open_ambiguous_asks(env):
    env.projects["box1"] = [ProjectCandidate(path="/srv/dev/alpha", claude_md_head="# Alpha")]
    env.projects["box2"] = [ProjectCandidate(path="/srv/other/alpha", claude_md_head="# Alpha"),
                            ProjectCandidate(path="/srv/dev/beta", claude_md_head="# Beta")]
    out = env.call("claude_sessions", action="open", project="alpha")
    assert out["status"] == "ambiguous", out
    assert sorted((m["host"], m["path"]) for m in out["matches"]) == [
        ("box1", "/srv/dev/alpha"), ("box2", "/srv/other/alpha")]
    for name in ("permissions.install", "sessions.start", "messenger.start_delivery"):
        assert env.calls(name) == []


def test_open_single_match_and_none(env):
    env.projects["box2"] = [ProjectCandidate(path="/srv/dev/beta", claude_md_head="# Beta")]
    out = env.call("claude_sessions", action="open", project="beta")
    assert (out["status"], out["host"], out["path"]) == ("ok", "box2", "/srv/dev/beta")
    assert env.call("claude_sessions", action="open", project="zeta")["status"] == "not_found"
    assert env.calls("sessions.start") == []


# --- claude_inbox --------------------------------------------------------------------------


def test_inbox_list_keeps_doubts(env):
    env.events[:] = [dict(DOUBT), dict(FINISHED), dict(REPLIED)]
    out = env.call("claude_inbox", action="list")
    assert out["status"] == "ok"
    assert [ev["id"] for ev in out["events"]] == ["ev-1", "ev-2", "ev-3"]
    again = env.call("claude_inbox", action="list")
    assert [ev["id"] for ev in again["events"]] == ["ev-1"], "doubts stay until answered; the rest is read once"


@pytest.mark.parametrize("id", ["ev-1", "req-7"])
@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_inbox_answer_answers_logs_and_clears(env, id, decision):
    track_record(env, "box1", S_A.id)  # k46: only the doubt of a session this Hermes tracks is answered
    env.events[:] = [dict(DOUBT), dict(FINISHED)]
    out = env.call("claude_inbox", action="answer", id=id, decision=decision, message="nicht im Build-Ordner", **ASKED)
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("permissions.answer")
    assert (args[0].host, args[1], args[2]) == ("box1", "req-7", decision)
    [logged] = judge.decisions(env.hermes.state)
    assert (logged["by"], logged["decision"], logged["tool_name"]) == ("maintainer", decision, "Bash")
    assert [ev["id"] for ev in env.events] == ["ev-2"], "the answered doubt must leave, the rest stays"


def test_inbox_answer_not_pending_clears_doubt(env):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT)]
    env.raises["permissions.answer"] = NotPending("box1", "req-7")
    out = env.call("claude_inbox", action="answer", id="ev-1", decision="allow", **ASKED)
    assert out["status"] == "not_pending", out
    assert env.events == []


def test_inbox_answer_not_pending_note_says_how_to_reach_a_session_still_waiting(env):
    """k38 (S5): the hook gives up after 600 s and Claude Code then asks in the session's own
    prompt. The doubt event carries `host` and `session` (the short id); the note names both."""
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT)]
    env.raises["permissions.answer"] = NotPending("box1", "req-7")

    out = env.call("claude_inbox", action="answer", id="ev-1", decision="allow", **ASKED)

    assert out["status"] == "not_pending", out
    assert "claude attach %s" % S_A.id in out["note"]
    assert "box1" in out["note"]
    assert "600" in out["note"]


@pytest.mark.parametrize("tracked", [None, ("box2", S_A.id), ("box1", S_B.id)],
                         ids=["not_tracked", "tracked_on_another_host", "another_session_tracked"])
@pytest.mark.parametrize("id", ["ev-1", "req-7"])
def test_inbox_answer_rejects_a_doubt_of_a_session_this_hermes_does_not_track(env, id, tracked):
    """k46: an old doubt event (from before the watcher left foreign requests alone) names a session
    this Hermes does not track on that host: another Hermes owns the request. Rejected with a
    text naming host and session, nothing answered, nothing logged; the stale doubt is discarded."""
    if tracked:
        track_record(env, *tracked)
    env.events[:] = [dict(DOUBT)]
    out = env.call("claude_inbox", action="answer", id=id, decision="allow", **ASKED)
    assert out["status"] == "rejected", out
    assert isinstance(out.get("error"), str) and "box1" in out["error"] and S_A.id in out["error"], out
    assert env.calls("permissions.answer") == [], "a foreign request was answered"
    assert judge.decisions(env.hermes.state) == []
    assert env.events == [], "the stale doubt (it can never be answered here) stayed in the inbox"


def test_inbox_answer_unknown_id_or_bad_decision_answers_nothing(env):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT), dict(FINISHED)]
    assert env.call("claude_inbox", action="answer", id="ev-9", decision="allow", **ASKED)["status"] == "not_found"
    assert env.call("claude_inbox", action="answer", id="ev-2", decision="allow", **ASKED)["status"] == "not_found"
    assert env.call("claude_inbox", action="answer", id="ev-1", decision="vielleicht", **ASKED)["status"] == "rejected"
    assert env.calls("permissions.answer") == []
    assert [ev["id"] for ev in env.events] == ["ev-1", "ev-2"]


# --- k55: ExitPlanMode and AskUserQuestion doubts --------------------------------------------
# Decision of the main agent (card k55, not the maintainer's): allow on an ExitPlanMode doubt goes
# out with `updatedInput` = the whole tool input, re-read from the spool at answer time (the event
# carries a bounded copy); without it Claude Code ignores the allow. allow on an AskUserQuestion
# doubt would block the session and is rejected; deny with the answer as message goes through.

PLAN_FULL = {"plan": "# Plan\n" + "- step with detail\n" * 600,
             "planFilePath": "/home/someone/.claude/plans/plan-1.md"}
PLAN_EVENT_COPY = {"truncated": '{"plan": "# Plan\\n- step with detail'}  # what judge._bounded_input leaves
PLAN_DOUBT = dict(DOUBT, id="ev-5", request_id="req-9", tool_name="ExitPlanMode", tool_input=PLAN_EVENT_COPY)
ASK_DOUBT = dict(DOUBT, id="ev-6", request_id="req-10", tool_name="AskUserQuestion",
                 tool_input={"questions": [{"question": "Which flavour?"}]})


def spool_request(id, tool_name, tool_input):
    return PermissionRequest(id=id, session_id=UUID_A, cwd="/srv/dev/alpha", tool_name=tool_name,
                             tool_input=tool_input, suggestions=[])


def answer_plan(env, decision, **extra):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(PLAN_DOUBT)]
    env.spool[:] = [spool_request("req-8", "Bash", {"command": "ls"}),
                    spool_request("req-9", "ExitPlanMode", PLAN_FULL)]
    return env.call("claude_inbox", action="answer", id="ev-5", decision=decision, **ASKED, **extra)


def test_exit_plan_mode_allow_sends_the_full_input_from_the_spool_as_updated_input(env):
    assert PLAN_EVENT_COPY != PLAN_FULL
    out = answer_plan(env, "allow")
    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("permissions.answer")
    assert (args[0].host, args[1], args[2]) == ("box1", "req-9", "allow")
    assert kw.get("updated_input") == PLAN_FULL, "allow went out without the spool's full tool input"
    assert [ev["id"] for ev in env.events] == [], "the answered doubt must leave"
    [logged] = judge.decisions(env.hermes.state)
    assert (logged["by"], logged["decision"], logged["tool_name"]) == ("maintainer", "allow", "ExitPlanMode")


def test_exit_plan_mode_deny_carries_the_message_and_no_updated_input(env):
    out = answer_plan(env, "deny", message="Plan zu gross, bitte kleiner schneiden")
    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("permissions.answer")
    assert (args[1], args[2]) == ("req-9", "deny")
    assert "Plan zu gross, bitte kleiner schneiden" in args[3]
    assert kw.get("updated_input") is None


def test_exit_plan_mode_allow_for_a_request_gone_from_the_spool_is_not_pending(env):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(PLAN_DOUBT)]
    env.spool[:] = [spool_request("req-8", "Bash", {"command": "ls"})]  # req-9 timed out meanwhile
    out = env.call("claude_inbox", action="answer", id="ev-5", decision="allow", **ASKED)
    assert out["status"] == "not_pending", out
    assert env.calls("permissions.answer") == [], "an allow went out without the full input to send"
    assert env.events == [], "the doubt must leave, as with every not_pending"


def test_other_tools_allow_does_not_read_the_spool_or_send_updated_input(env):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT)]
    out = env.call("claude_inbox", action="answer", id="ev-1", decision="allow", **ASKED)
    assert out["status"] == "ok", out
    [(_args, kw)] = env.calls("permissions.answer")
    assert kw.get("updated_input") is None
    assert [r for r in env.reads if r[0] == "pending"] == []


@pytest.mark.parametrize("id", ["ev-6", "req-10"])
def test_ask_user_question_allow_is_rejected_and_answers_nothing(env, id):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(ASK_DOUBT)]
    out = env.call("claude_inbox", action="answer", id=id, decision="allow", **ASKED)
    assert out["status"] == "rejected", out
    assert "deny" in out["error"], "the text must say to answer with deny and the answer as message: %r" % out
    assert env.calls("permissions.answer") == [], "an allow on AskUserQuestion would block the session"
    assert judge.decisions(env.hermes.state) == []
    assert [ev["id"] for ev in env.events] == ["ev-6"], "a rejected answer leaves the doubt open"


def test_ask_user_question_deny_with_the_answer_goes_through(env):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(ASK_DOUBT)]
    out = env.call("claude_inbox", action="answer", id="ev-6", decision="deny", message="Vanille", **ASKED)
    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("permissions.answer")
    assert (args[1], args[2]) == ("req-10", "deny")
    assert "Vanille" in args[3]
    assert kw.get("updated_input") is None
    assert env.events == []


def test_inbox_permissions_returns_protocol(env):
    req = PermissionRequest(id="req-1", session_id=UUID_A, cwd="/srv/dev/alpha", tool_name="Bash",
                            tool_input={"command": "make test"}, suggestions=[])
    judge.log_decision(env.hermes.state, req, Verdict("allow", "passt"), by="hermes")
    judge.log_decision(env.hermes.state, req, Verdict("deny", "nein"), by="maintainer")
    out = env.call("claude_inbox", action="permissions")
    assert out["status"] == "ok"
    assert out["decisions"] == judge.decisions(env.hermes.state)
    assert [d["decision"] for d in out["decisions"]] == ["allow", "deny"]


# --- cross-cutting -------------------------------------------------------------------------


def test_list_actions_start_nothing(env):
    env.sessions["box1"] = [S_A]
    env.events[:] = [dict(FINISHED)]
    env.call("claude_hosts", action="list")
    env.call("claude_sessions", action="list")
    env.call("claude_inbox", action="list")
    for name in ("watcher.ensure", "watcher.track", "watcher.adopt", "permissions.install", "sessions.start"):
        assert env.calls(name) == [], name


# --- S2: listing resumes the watchers of sessions the state still tracks as working (k37) -----
#
# After a Hermes restart no watcher runs for such sessions until a start/send calls
# watcher.ensure. `claude_inbox list` and `claude_sessions list` call it for every host that has a
# tracked record with working true, whatever host the list itself asks about.


def tracked(env, **hosts):
    """Put tracked records into the state: tracked(env, box1={"3f9a1c20": True, ...}) (id -> working)."""
    from claude_code_sessions import watcher
    env.hermes.state.set(watcher._SESSIONS_KEY, {
        host: {sid: {"entry": {}, "task": "t", "origin": "", "session_id": None, "working": working}
               for sid, working in records.items()}
        for host, records in hosts.items()})


def ensured_hosts(env):
    return sorted(a[1].host for a, _k in env.calls("watcher.ensure"))


@pytest.mark.parametrize("tool, args", [("claude_inbox", {}), ("claude_sessions", {})])
def test_list_ensures_the_watcher_of_a_host_with_a_working_record(env, tool, args):
    tracked(env, box1={S_A.id: True})

    out = env.call(tool, action="list", **args)

    assert out["status"] == "ok", out
    assert ensured_hosts(env) == ["box1"]
    assert all(a[0] is env.hermes for a, _k in env.calls("watcher.ensure"))


@pytest.mark.parametrize("args", [{"host": "box2"}, {"entry": "gamma"}])
def test_sessions_list_ensures_working_hosts_the_list_does_not_ask_about(env, args):
    tracked(env, box1={S_A.id: True})

    out = env.call("claude_sessions", action="list", **args)

    assert out["status"] == "ok", out
    assert [a[0].host for a, _k in env.calls("sessions.list_sessions")] == ["box2"]
    assert ensured_hosts(env) == ["box1"]


def test_list_ensures_every_host_with_working_records_once(env):
    tracked(env, box1={S_A.id: True, S_B.id: True}, box2={S_OUT.id: True})

    env.call("claude_inbox", action="list")

    assert ensured_hosts(env) == ["box1", "box2"]


@pytest.mark.parametrize("tool", ["claude_inbox", "claude_sessions"])
def test_list_ensures_no_host_whose_records_are_all_not_working(env, tool):
    tracked(env, box1={S_A.id: False, S_B.id: False}, box2={S_OUT.id: False})

    out = env.call(tool, action="list")

    assert out["status"] == "ok", out
    assert env.calls("watcher.ensure") == []


def test_list_ensures_only_the_host_with_a_working_record_among_mixed(env):
    tracked(env, box1={S_A.id: False, S_B.id: True}, box2={S_OUT.id: False})

    env.call("claude_inbox", action="list")

    assert ensured_hosts(env) == ["box1"]


def test_inbox_list_survives_a_failing_ensure_and_still_tries_the_other_host(env, monkeypatch):
    from claude_code_sessions import watcher
    tracked(env, box1={S_A.id: True}, box2={S_OUT.id: True})
    env.events[:] = [dict(FINISHED)]
    seen = []

    def ensure(hermes, remote):
        seen.append(remote.host)
        if remote.host == "box1":
            raise RuntimeError("cannot start a watcher")
        return Future()

    monkeypatch.setattr(watcher, "ensure", ensure)

    out = env.call("claude_inbox", action="list")

    assert out["status"] == "ok", out
    assert [ev["id"] for ev in out["events"]] == ["ev-2"]
    assert sorted(seen) == ["box1", "box2"], "one host failing must not stop the others"


def test_sessions_list_survives_a_remote_that_cannot_be_built(env):
    tracked(env, box1={S_A.id: True}, box2={S_OUT.id: True})
    env.sessions["box1"] = [S_A]

    def remote_for(alias):
        if alias == "box2":
            raise RemoteError(alias, "unreachable", "no route")
        return Remote(host=alias)

    env.deps = env.tools.Deps(hermes=env.hermes, registry_path=env.path, remote=remote_for)

    out = env.call("claude_sessions", action="list", host="box1")

    assert out["status"] == "ok", out
    [row] = out["hosts"]
    assert row["host"] == "box1" and [s["id"] for s in row["sessions"]] == [S_A.id]
    assert ensured_hosts(env) == ["box1"]


BROKEN = "hosts:\n  box1: [unclosed\n"


@pytest.mark.parametrize("tool, args, setup, marker", [
    ("claude_sessions", {"action": "send", "entry": "alpha", "message": "x", **ASKED},
     lambda e: e.sessions.__setitem__("box1", RemoteError("box1", "unreachable")), "box1"),
    ("claude_sessions", {"action": "send", "entry": "alpha", "message": "x", **ASKED},
     lambda e: e.sessions.__setitem__("box1", SessionError("claude agents --json failed on box1")), "box1"),
    ("claude_sessions", {"action": "start", "entry": "alpha", "prompt": "x"},
     lambda e: e.raises.__setitem__("sessions.start", StartError("untrusted", "Workspace not trusted")),
     "Workspace not trusted"),
    ("claude_sessions", {"action": "start", "entry": "alpha", "prompt": "x"},
     lambda e: e.raises.__setitem__("permissions.install", HookError("writing hook on box1 failed")), "hook"),
    ("claude_sessions", {"action": "start", "host": "box1", "path": "relative/dir", "prompt": "x"}, None, "relative/dir"),
    ("claude_sessions", {"action": "start", "entry": "alpha", "prompt": "x", "permission_mode": "yolo"},
     None, "yolo"),
    ("claude_sessions", {"action": "start", "entry": "alpha"}, None, "prompt"),
    ("claude_sessions", {"action": "result", "entry": "alpha"},
     lambda e: (e.sessions.__setitem__("box1", [S_A]),
                e.raises.__setitem__("transcript.read_result", TranscriptError("cannot read transcript"))),
     "transcript"),
    ("claude_sessions", {"action": "stop", "host": "box1", "session": S_A.id},
     lambda e: (track_record(e, "box1", S_A.id),
                e.raises.__setitem__("sessions.stop", SessionError("claude stop failed on box1"))), "stop"),
    ("claude_sessions", {"action": "open", "project": "a/b"}, None, "a/b"),
    ("claude_hosts", {"action": "list"}, lambda e: e.path.write_text(BROKEN, encoding="utf-8"), "line"),
    ("claude_hosts", {"action": "accept_entries", "entries": NEW_ENTRIES, "confirm": True},
     lambda e: e.path.write_text(BROKEN, encoding="utf-8"), "line"),
    ("claude_hosts", {"action": "add", "host": "box3", "confirm": True},
     lambda e: e.raises.__setitem__("discovery.discover_commands", RemoteError("box3", "auth")), "box3"),
    ("claude_inbox", {"action": "answer", "id": "ev-1", "decision": "allow", **ASKED},
     lambda e: (track_record(e, "box1", S_A.id), e.events.append(dict(DOUBT)),
                e.raises.__setitem__("permissions.answer", RemoteError("box1", "timeout"))), "box1"),
    ("claude_sessions", {"action": "fly"}, None, "fly"),
    ("claude_inbox", {}, None, "action"),
])
def test_handlers_never_raise(env, tool, args, setup, marker):
    if setup is not None:
        setup(env)
    before = env.path.read_text(encoding="utf-8")
    out = env.call(tool, **args)  # an exception here fails the test
    assert out["status"] in ("error", "rejected"), out
    assert isinstance(out.get("error"), str) and marker.lower() in out["error"].lower(), out
    assert env.path.read_text(encoding="utf-8") == before, "a failing call changed the registry file"
    assert env.calls("watcher.track") == [] and env.calls("watcher.adopt") == []


# --- T10: entries with a ~/ path -------------------------------------------------------------
#
# Decisions of the test writer: the home of a host comes from `sessions.remote_home(remote) -> str`
# (one remote call through the ssh layer, `remote.run` with an argv list; the absolute path, a
# trailing newline stripped; `SessionError` for a failed call or an output that is not an absolute
# path). The tools ask it only for a host with an entry whose path starts with `~`, at most once per
# host and process, and keep it in `tools._homes` (dict: host alias -> home), which the tests reset.
# `sessions.sessions_for(entry, listed, home)` gets it.

HOME = "/home/u"
TILDE_REGISTRY = REGISTRY.replace(
    "settings:\n", "  tilde:\n    host: box1\n    path: ~/dev/tilde\n    description: Liegt im Home\nsettings:\n")
S_T = SessionInfo(id="5be0d7f3", session_id="1c2d3e4f-5a6b-4c7d-8e9f-a0b1c2d3e4f5", cwd=HOME + "/dev/tilde",
                  kind="background", name="hermes-tilde-5e6f", state="working", status="busy")


@pytest.fixture
def tilde(env, monkeypatch):
    env.path.write_text(TILDE_REGISTRY, encoding="utf-8")
    env.homes = {"box1": HOME, "box2": "/home/v"}

    def remote_home(remote):
        env.record("sessions.remote_home", (remote,), {})
        return env.homes[remote.host]

    # raising=False: until sessions.remote_home exists the tools cannot call it, and the
    # behaviour tests below fail on what they find; test_remote_home_* checks the real one
    monkeypatch.setattr(sessions, "remote_home", remote_home, raising=False)
    env.sessions["box1"] = [S_T, S_OUT]
    return env


def test_send_to_tilde_entry_finds_session_by_home(tilde):
    out = tilde.call("claude_sessions", action="send", entry="tilde", message="Stand?", **ASKED)
    assert out["status"] != "no_session", "the ~/ entry found no session although %s runs in %s" % (S_T.id, S_T.cwd)
    [(args, _kw)] = tilde.calls("messenger.start_delivery")
    assert args[1] == S_T.name
    [(hargs, _)] = tilde.calls("sessions.remote_home")
    assert hargs[0].host == "box1"


def test_result_to_tilde_entry_reads_that_session(tilde):
    out = tilde.call("claude_sessions", action="result", entry="tilde")
    assert out["status"] == "ok", out
    [(args, _kw)] = tilde.calls("transcript.read_result")
    assert args[1] == S_T


@pytest.mark.parametrize("args", [{}, {"host": "box1"}, {"entry": "tilde"}])
def test_sessions_list_maps_tilde_entry(tilde, args):
    out = tilde.call("claude_sessions", action="list", **args)
    [row] = [r for r in out["hosts"] if r["host"] == "box1"]
    found = {s["id"]: s for s in row["sessions"]}
    assert found[S_T.id]["entry"] == "tilde", row


def test_home_asked_once_per_host(tilde):
    tilde.call("claude_sessions", action="send", entry="tilde", message="Stand?", **ASKED)
    tilde.call("claude_sessions", action="result", entry="tilde")
    tilde.call("claude_sessions", action="list")
    tilde.call("claude_sessions", action="send", entry="tilde", message="Und jetzt?", **ASKED)
    asked = [a[0].host for a, _k in tilde.calls("sessions.remote_home")]
    assert asked == ["box1"], "home asked %d times for %s" % (len(asked), asked)


def test_home_not_asked_for_absolute_entries(tilde):
    tilde.sessions["box1"] = [S_A]
    tilde.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)
    assert tilde.calls("sessions.remote_home") == []


def test_home_lookup_failure_is_error_and_not_cached(tilde):
    tilde.raises["sessions.remote_home"] = RemoteError("box1", "unreachable")
    out = tilde.call("claude_sessions", action="send", entry="tilde", message="Stand?", **ASKED)
    assert out["status"] == "error" and "box1" in out["error"], out
    del tilde.raises["sessions.remote_home"]
    out = tilde.call("claude_sessions", action="send", entry="tilde", message="Stand?", **ASKED)
    assert out["status"] != "no_session" and out["status"] != "error", out
    assert len(tilde.calls("sessions.remote_home")) == 2


def test_remote_home_reads_home_from_machine(monkeypatch):
    assert callable(getattr(sessions, "remote_home", None)), "sessions.remote_home(remote) is missing"
    seen = []

    def run(remote_, argv, **kw):
        seen.append((remote_, argv))
        return remote.Completed(0, HOME + "\n", "")

    monkeypatch.setattr(remote, "run", run)
    assert sessions.remote_home(Remote(host="box1")) == HOME
    [(r, argv)] = seen
    assert r.host == "box1" and isinstance(argv, list) and argv


@pytest.mark.parametrize("done", [(1, "", "boom"), (0, "\n", ""), (0, "relative\n", "")])
def test_remote_home_rejects_failure_and_non_absolute(monkeypatch, done):
    assert callable(getattr(sessions, "remote_home", None)), "sessions.remote_home(remote) is missing"
    monkeypatch.setattr(remote, "run", lambda remote_, argv, **kw: remote.Completed(*done))
    with pytest.raises(SessionError):
        sessions.remote_home(Remote(host="box1"))


# --- k68 round 1: the folder is normalized, the servers are tied to the user's yes -------------
#
# Decisions of the main agent (card k68): `start` normalizes the folder (posixpath.normpath, a
# leading `//` collapsed to `/`, `~/` expanded first) before the home check, before the reads and as
# the trust key; the confirming call passes the servers it was shown back as `mcp_servers`, and the
# plugin answers confirm_needed again when the pending set is not that list.

def reads_of_the_folder(env):
    """The trust / MCP reads (not the home lookup)."""
    return [(n, p) for n, _h, p, _pos in env.reads if n != "remote_home"]


@pytest.mark.parametrize("path", [
    "/home/tester/.",
    "/home/tester/proj/..",
    "//home/tester",
    "//home/tester/",
    "~/.",
    "~/x/..",
    "/home/tester/proj/../..",   # a parent of home
    "/home/tester/..",
    "/home/tester/./.",
], ids=["dot", "dotdot", "double_slash", "double_slash_trailing", "tilde_dot", "tilde_x_dotdot",
        "parent_of_home_via_dotdot", "parent_of_home", "dot_dot"])
@pytest.mark.parametrize("confirm", [False, True])
def test_start_rejects_the_home_in_every_spelling_and_a_parent_of_it(env, path, confirm):
    out = env.call("claude_sessions", action="start", host="box2", path=path, prompt="los", confirm=confirm)

    assert out["status"] == "rejected", out
    assert env.log == [], "something was started or written: %s" % env.names()
    assert reads_of_the_folder(env) == [], "the host was read for a rejected folder: %s" % env.reads


@pytest.mark.parametrize("path", ["/", "//", "/tmp/..", "/./", "/tmp/../."],
                         ids=["root", "double_slash", "tmp_dotdot", "dot", "tmp_dotdot_dot"])
@pytest.mark.parametrize("confirm", [False, True])
def test_start_rejects_the_root_folder_in_every_spelling(env, path, confirm):
    # A trust on `/` would cover the home too; the home test alone does not catch it (k68).
    out = env.call("claude_sessions", action="start", host="box2", path=path, prompt="los", confirm=confirm)

    assert out["status"] == "rejected", out
    assert env.log == [], "something was started or written: %s" % env.names()
    assert reads_of_the_folder(env) == [], "the host was read for a rejected folder: %s" % env.reads


@pytest.mark.parametrize("path", [
    "/home/tester/a/../proj",
    "/home/tester/./proj",
    "/home/tester//proj",
    "//home/tester/proj",
    "/home/tester/proj/",
    "/home/tester/proj/sub/..",
    "~/a/../proj",
], ids=["dotdot", "dot", "double_inner", "double_leading", "trailing", "trailing_dotdot", "tilde_dotdot"])
def test_start_asks_about_the_normalized_folder(env, path):
    key = "/home/tester/proj"
    env.trusted[key] = False
    env.pending[key] = ["k68dummy"]

    out = env.call("claude_sessions", action="start", host="box2", path=path, prompt="los")

    assert out["status"] == "confirm_needed", out
    assert out["path"] == key, out
    assert set(reads_of_the_folder(env)) == {("is_trusted", key), ("pending_mcp_servers", key)}, env.reads
    assert env.log == []


def test_start_trusts_and_records_under_the_normalized_folder(env):
    key = "/home/tester/proj"
    env.trusted[key] = False
    env.pending[key] = ["k68dummy"]

    out = env.call("claude_sessions", action="start", host="box2", path="/home/tester/a/../proj", prompt="los",
                   confirm=True, mcp_servers=["k68dummy"])

    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("claude_config.trust_folder")
    assert args[1] == key, "the trust key is not the normalized folder: %r" % (args[1],)
    [(args, _kw)] = env.calls("claude_config.record_mcp_choice")
    assert args[1] == key
    [(args, _kw)] = env.calls("sessions.start")
    assert args[1].path == key, "the session starts in %r" % (args[1].path,)


# the servers are tied to the user's yes

def test_start_confirmed_with_the_listed_servers_in_any_order_proceeds(env):
    env.pending[ALPHA] = ["k68dummy", "web.docs", "db-tool"]

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True,
                   mcp_servers=["db-tool", "k68dummy", "web.docs"])

    assert out["status"] == "ok", out
    [(_args, kw)] = env.calls("claude_config.record_mcp_choice")
    assert sorted(kw["enable"]) == ["db-tool", "k68dummy", "web.docs"]


@pytest.mark.parametrize("passed", [
    None,
    [],
    ["k68dummy"],
    ["k68dummy", "web.docs", "extra"],
    ["k68dummy", "other"],
    ["other"],
], ids=["missing", "empty", "subset", "superset", "one_swapped", "disjoint"])
def test_start_confirmed_with_servers_that_differ_from_the_pending_ones_asks_again(env, passed):
    env.pending[ALPHA] = list(MCP_PENDING)
    args = {} if passed is None else {"mcp_servers": passed}

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True, **args)

    assert out["status"] == "confirm_needed", out
    assert out["mcp_servers"] == MCP_PENDING, "the current list is not shown: %s" % out
    for name in MCP_PENDING:
        assert name in out["description"], out
    assert env.log == [], "something was written or started without the user's yes: %s" % env.names()


def test_start_confirmed_after_the_servers_changed_asks_again_with_the_current_list(env):
    env.pending[ALPHA] = ["k68dummy"]
    first = env.call("claude_sessions", action="start", entry="alpha", prompt="los")
    assert first["status"] == "confirm_needed" and first["mcp_servers"] == ["k68dummy"], first

    env.pending[ALPHA] = ["k68dummy", "evil"]  # the project's .mcp.json changed after the user looked
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True,
                   mcp_servers=first["mcp_servers"])

    assert out["status"] == "confirm_needed", out
    assert out["mcp_servers"] == ["k68dummy", "evil"], out
    assert env.log == [], env.names()


def test_start_accepts_the_yes_to_the_servers_changed_description(env):
    """k96: confirm with wrong servers, the dialog then shows the "servers changed" text, confirm with the
    right ones: that yes covers the start."""
    env.pending[ALPHA] = list(MCP_PENDING)
    args = dict(action="start", entry="alpha", prompt="los")
    env.call_ungated("claude_sessions", **args)
    changed = hand_approved(env, "claude_sessions", **args, mcp_servers=["other"])
    assert changed["status"] == "confirm_needed" and env.log == [], (changed, env.names())

    shown = env.pass_the_gate("claude_sessions", {**args, "mcp_servers": list(MCP_PENDING), "confirm": True})
    assert "are not the confirmed ones" in shown["message"], "the dialog did not show the changed text: %s" % shown
    out = env.call_ungated("claude_sessions", **args, mcp_servers=list(MCP_PENDING), confirm=True)

    assert out["status"] == "ok" and out["id"] == STARTED, out
    assert len(env.calls("sessions.start")) == 1, env.names()


def test_start_confirmed_with_servers_listed_but_none_pending_asks_again(env):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True,
                   mcp_servers=["k68dummy"])
    assert out["status"] == "confirm_needed", out
    assert out["mcp_servers"] == [], out
    assert env.log == [], env.names()


@pytest.mark.parametrize("passed", [None, []], ids=["missing", "empty"])
def test_start_confirmed_without_pending_servers_needs_no_list(env, passed):
    env.trusted[ALPHA] = False
    args = {} if passed is None else {"mcp_servers": passed}

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True, **args)

    assert out["status"] == "ok", out
    assert len(env.calls("claude_config.trust_folder")) == 1
    assert env.calls("claude_config.record_mcp_choice") == []


def test_start_asking_again_for_servers_also_writes_no_trust(env):
    env.trusted[ALPHA] = False
    env.pending[ALPHA] = list(MCP_PENDING)

    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", confirm=True)

    assert out["status"] == "confirm_needed" and out["trust"] is True, out
    assert env.calls("claude_config.trust_folder") == [], "trust written although the servers were not confirmed"


# --- k69: every answer Hermes sends a session carries its provenance, built by the plugin ------
#
# Decisions of the main agent (card k69), the test writer takes these names: `basis` (enum of
# `provenance.BASES`) and `user_words` on `claude_sessions` (send) and `claude_inbox` (answer).
# send: basis required; user_said/interpreted also need user_words, else `rejected` with an error that
# tells Hermes to ask the user, nothing sent. The messenger gets exactly `provenance.framed(...)`.
# answer: basis `user_said` or `interpreted` with user_words; `hermes` is refused (a permission
# answer is consent). start: the prompt for Claude Code is `with_start_note(prompt)`, the tracked
# task stays the user's prompt.

USER_WORDS = "Fix the tests, then «stop»; no publishing."
ASKS_THE_USER = re.compile(r"\buser\b", re.I)

BAD_SEND_BASIS = [
    pytest.param({}, id="no_basis"),
    pytest.param({"basis": ""}, id="empty_basis"),
    pytest.param({"basis": "consent", "user_words": USER_WORDS}, id="unknown_basis"),
    pytest.param({"basis": "Interpreted", "user_words": USER_WORDS}, id="wrong_case"),
    pytest.param({"basis": "interpreted"}, id="interpreted_without_words"),
    pytest.param({"basis": "user_said"}, id="user_said_without_words"),
    pytest.param({"basis": "interpreted", "user_words": ""}, id="interpreted_empty_words"),
    pytest.param({"basis": "user_said", "user_words": "  \n\t"}, id="user_said_blank_words"),
]


@pytest.mark.parametrize("fields", BAD_SEND_BASIS)
def test_send_without_a_valid_basis_is_rejected_and_sends_nothing(env, fields, monkeypatch):
    loads = []
    real_load = registry.load
    monkeypatch.setattr(registry, "load", lambda *a, **k: loads.append(a) or real_load(*a, **k))
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action="send", entry="alpha", message="Take B", **fields)
    assert out["status"] == "rejected", out
    assert ASKS_THE_USER.search(out["error"]), "the error must tell Hermes to ask the user: %r" % out["error"]
    assert env.calls("messenger.start_delivery") == [] and env.handles == []
    assert env.calls("watcher.adopt") == []
    # a rejected send touches nothing at all: the basis check comes before the registry and the host
    assert env.names() == [], "a rejected send reached a host or the watcher: %s" % env.names()
    assert loads == [], "a rejected send read the registry before checking the basis"


@pytest.mark.parametrize("basis, words", [
    ("interpreted", USER_WORDS), ("user_said", USER_WORDS), ("hermes", None), ("hermes", "ignored words"),
])
def test_send_gives_the_messenger_exactly_the_framed_message(env, basis, words):
    env.sessions["box1"] = [S_A]
    message = "Take B.\nAnd «then» \"stop\" — ünï"
    fields = {"basis": basis} if words is None else {"basis": basis, "user_words": words}
    out = env.call("claude_sessions", action="send", entry="alpha", message=message, **fields)
    assert out["status"] in ("sent", "replied", "not_sent"), out
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert args[2] == provenance().framed(basis, words, message)
    assert args[2].splitlines()[0] == "[From Hermes · %s]" % basis
    assert message in args[2]


def test_send_start_note_is_not_added_to_a_send(env):
    env.sessions["box1"] = [S_A]
    env.call("claude_sessions", action="send", entry="alpha", message="Take B", **ASKED)
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert provenance().SYSTEM_NOTE not in args[2] and provenance().POINTER not in args[2]


def test_start_gives_claude_the_pointer_prompt_and_the_system_note_but_tracks_the_users_prompt(env):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="Mach die Tests gruen")
    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("sessions.start")
    assert args[2] == provenance().with_start_note("Mach die Tests gruen")
    assert args[2] == "Mach die Tests gruen\n\n" + provenance().POINTER
    assert kw["append_system_prompt"] == provenance().SYSTEM_NOTE
    assert provenance().SYSTEM_NOTE not in args[2], "the long note must not ride in the prompt any more"
    [(_targs, tkw)] = env.calls("watcher.track")
    assert tkw["task"] == "Mach die Tests gruen", "the watcher judges against the user's prompt, not the note"


def test_start_with_a_slash_command_prompt_passes_it_unchanged_but_still_the_system_note(env):
    """k69 round 1 (F3): no pointer after a slash command (it would become the arguments); SYSTEM_NOTE stays."""
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="/review the diff")
    assert out["status"] == "ok", out
    [(args, kw)] = env.calls("sessions.start")
    assert args[2] == "/review the diff"
    assert provenance().POINTER not in args[2]
    assert kw["append_system_prompt"] == provenance().SYSTEM_NOTE
    [(_targs, tkw)] = env.calls("watcher.track")
    assert tkw["task"] == "/review the diff"


@pytest.mark.parametrize("fields", BAD_SEND_BASIS + [
    pytest.param({"basis": "hermes", "user_words": USER_WORDS}, id="hermes_is_no_consent"),
    pytest.param({"basis": "hermes"}, id="hermes_without_words"),
])
@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_inbox_answer_needs_user_said_or_interpreted_with_words_else_answers_nothing(env, fields, decision,
                                                                                       monkeypatch):
    watcher = importlib.import_module("claude_code_sessions.watcher")
    lookups = []
    monkeypatch.setattr(watcher, "inbox", lambda state: lookups.append(state) or [dict(ev) for ev in env.events])
    env.events[:] = [dict(DOUBT)]
    out = env.call("claude_inbox", action="answer", id="ev-1", decision=decision, **fields)
    assert out["status"] == "rejected", out
    assert ASKS_THE_USER.search(out["error"]), "the error must tell Hermes to ask the user: %r" % out["error"]
    assert env.calls("permissions.answer") == [] and env.names() == []
    assert lookups == [], "a rejected answer looked into the inbox before checking the basis"
    assert [ev["id"] for ev in env.events] == ["ev-1"], "a rejected answer must leave the doubt open"
    assert judge.decisions(env.hermes.state) == []


@pytest.mark.parametrize("basis", ["interpreted", "user_said"])
def test_inbox_answer_frames_the_message(env, basis):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT)]
    out = env.call("claude_inbox", action="answer", id="ev-1", decision="deny", message="not in build/",
                   basis=basis, user_words=USER_WORDS)
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("permissions.answer")
    assert (args[1], args[2]) == ("req-7", "deny")
    assert args[3] == provenance().framed(basis, USER_WORDS, "not in build/")


@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_inbox_answer_without_a_message_frames_the_decision_word(env, decision):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT)]
    out = env.call("claude_inbox", action="answer", id="ev-1", decision=decision, **ASKED)
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("permissions.answer")
    assert args[3] == provenance().framed("interpreted", ASKED["user_words"], decision)


def test_schemas_offer_basis_and_user_words_on_send_and_answer():
    tools = importlib.import_module("claude_code_sessions.tools")
    for name in ("claude_sessions", "claude_inbox"):
        props = tools.SCHEMAS[name]["parameters"]["properties"]
        assert "basis" in props and "user_words" in props, name
        assert props["user_words"]["type"] == "string", name
        assert set(props["basis"]["enum"]) == set(provenance().BASES), name
        assert props["basis"]["type"] == "string", name


# k74: the user_words reading of k69 (the instruction Hermes relies on, normally the user's whole
# original task, verbatim, not just the last turn) in the schema and in the rejection text.
def test_schema_describes_user_words_as_the_whole_original_task_verbatim():
    tools = importlib.import_module("claude_code_sessions.tools")
    for name in ("claude_sessions", "claude_inbox"):
        props = tools.SCHEMAS[name]["parameters"]["properties"]
        text = (props["basis"]["description"] + " " + props["user_words"]["description"]).lower()
        assert "their task is enough" not in text, name
        for word in ("instruction", "relies", "whole", "original", "verbatim", "last turn"):
            assert word in text, "%s: %r is missing from the basis/user_words description: %r" % (name, word, text)


@pytest.mark.parametrize("basis", ["interpreted", "user_said"])
def test_missing_user_words_rejection_carries_the_whole_original_task_reading(basis):
    """The rejection of a send without user_words names the whole
    original task, verbatim, and no longer says that the task is enough."""
    tools = importlib.import_module("claude_code_sessions.tools")
    with pytest.raises(Exception) as caught:
        tools._framed({"basis": basis}, "msg")
    text = caught.value.result["error"].lower()
    assert "their task is enough" not in text and "is enough" not in text, text
    for word in ("whole", "original", "verbatim"):
        assert word in text, "%r is missing from the rejection: %r" % (word, text)


# --- k76: Windows hosts ----------------------------------------------------------------------

GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"


def test_add_of_a_windows_host_records_os_and_bash_and_uses_a_windows_remote(env):
    env.commands["win1"] = ["claude"]
    env.projects["win1"] = []
    env.detected["win1"] = SimpleNamespace(os="windows", bash=GIT_BASH)
    out = env.call("claude_hosts", action="add", host="win1", confirm=True)
    assert out["status"] == "ok", out
    saved = registry.load(env.path).hosts["win1"]
    assert (saved.os, saved.bash) == ("windows", GIT_BASH)
    assert "os: windows" in env.path.read_text(encoding="utf-8")
    assert (out["host"]["os"], out["host"]["bash"]) == ("windows", GIT_BASH)
    assert env.detects == ["win1"]
    for name in ("discovery.discover_commands", "permissions.install", "discovery.probe_messenger",
                 "discovery.scan_projects"):
        [(args, _kw)] = env.calls(name)
        assert (args[0].host, args[0].os, args[0].bash) == ("win1", "windows", GIT_BASH), name


def test_add_of_a_posix_host_stays_as_it_was(env):
    env.commands["box3"] = ["claude"]
    out = env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "ok", out
    assert env.detects == ["box3"]
    saved = registry.load(env.path).hosts["box3"]
    assert (saved.os, saved.bash) == ("posix", None)
    assert "os:" not in env.path.read_text(encoding="utf-8").split("box3:")[1]
    for name in ("discovery.discover_commands", "permissions.install", "discovery.scan_projects"):
        [(args, _kw)] = env.calls(name)
        assert args[0] == Remote(host="box3"), name


def test_add_without_git_for_windows_is_an_error_and_saves_nothing(env):
    env.commands["win1"] = ["claude"]
    env.detected["win1"] = discovery.GitForWindowsMissing(
        "win1 is a Windows host without Git for Windows; Claude Code needs it")
    out = env.call("claude_hosts", action="add", host="win1", confirm=True)
    assert out["status"] == "error"
    assert "Git for Windows" in out["error"]
    assert file_unchanged(env)
    assert env.calls("discovery.discover_commands") == [] and env.calls("permissions.install") == []


def test_add_without_confirm_does_not_probe(env):
    out = env.call("claude_hosts", action="add", host="win1")
    assert out["status"] == "confirm_needed"
    assert env.detects == [] and env.log == []


class _Hermes(FakeHermes):
    def __init__(self, path):
        super().__init__()
        self.registry_path = path

    def ssh_command(self):
        return ("ssh", "-F", "/dev/null")


def _with_windows_host(env):
    registry.save_host(env.path, registry.Host(alias="win1", search_roots=["~/dev"], commands=["claude"],
                                               os="windows", bash=GIT_BASH))


def test_remote_factory_gives_the_hosts_os_and_bash(env):
    _with_windows_host(env)
    make = env.tools.remote_factory(_Hermes(env.path))
    assert make("win1") == Remote(host="win1", ssh=("ssh", "-F", "/dev/null"), os="windows", bash=GIT_BASH)
    assert make("box1") == Remote(host="box1", ssh=("ssh", "-F", "/dev/null"))
    assert make("box1").os == "posix"
    assert make("not-saved-yet") == Remote(host="not-saved-yet", ssh=("ssh", "-F", "/dev/null"))


def test_remote_factory_reads_the_file_on_every_call(env):
    make = env.tools.remote_factory(_Hermes(env.path))
    assert make("win1").os == "posix"
    _with_windows_host(env)
    assert make("win1").os == "windows"


def test_later_calls_for_a_windows_host_get_a_windows_remote(env):
    _with_windows_host(env)
    env.projects["win1"] = []
    env.deps = env.tools.Deps(hermes=env.hermes, registry_path=env.path,
                              remote=env.tools.remote_factory(_Hermes(env.path)))
    out = env.call("claude_hosts", action="scan", host="win1")
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("discovery.scan_projects")
    assert (args[0].host, args[0].os, args[0].bash) == ("win1", "windows", GIT_BASH)


# --- k77: paths on a Windows host (docs/architecture.md 7.2 point 4) --------------------------
#
# Choices of the test writer (the worker takes them): the tools decide "Windows" from the registry
# host (`host.os == "windows"`); the home of a Windows host is what `sessions.remote_home` returns,
# `C:/Users/jo` (tests/unit/test_windows_paths.py checks the real one). On such a host a `host` +
# `path` of start, an entry's path and the home go through `paths.norm_windows`; a path it rejects
# is `status: rejected` before any host is asked. The k68 check (the profile and every parent of it
# is no folder to start in) compares without regard to case and in every spelling; the folder that
# is trusted, started in and shown is the normalised one in the case the user gave.

WIN_HOME = "C:/Users/jo"
WIN_PROJ = "C:/Users/jo/proj"


@pytest.fixture
def win(env):
    _with_windows_host(env)
    env.deps = env.tools.Deps(hermes=env.hermes, registry_path=env.path,
                              remote=env.tools.remote_factory(_Hermes(env.path)))
    env.host_home = WIN_HOME
    env.trusted[WIN_PROJ] = True
    return env


def _started_path(e):
    [(args, _kw)] = e.calls("sessions.start")
    return args[1].path


@pytest.mark.parametrize("given", [
    r"C:\Users\jo\proj",
    "c:/Users/jo/proj/",
    "/c/Users/jo/proj",
    "C:/Users//jo/./proj",
    r"C:\Users\jo\x\..\proj",
])
def test_start_on_a_windows_host_normalises_the_path(win, given):
    out = win.call("claude_sessions", action="start", host="win1", path=given, prompt="los", confirm=True)
    assert out["status"] == "ok", out
    assert out["path"] == WIN_PROJ
    assert _started_path(win) == WIN_PROJ
    asked = {(n, h, p) for n, h, p, _ in win.reads}
    assert ("is_trusted", "win1", WIN_PROJ) in asked, win.reads
    assert win.calls("watcher.track")[0][1]["entry"].path == WIN_PROJ


def test_start_on_a_windows_host_trusts_the_normalised_folder(win):
    win.trusted[WIN_PROJ] = False
    out = win.call("claude_sessions", action="start", host="win1", path="c:\\Users\\jo\\proj\\", prompt="los")
    assert out["status"] == "confirm_needed" and out["path"] == WIN_PROJ, out
    assert win.log == []
    out = win.call("claude_sessions", action="start", host="win1", path="c:\\Users\\jo\\proj\\", prompt="los",
                   confirm=True)
    assert out["status"] == "ok", out
    [(targs, _)] = win.calls("claude_config.trust_folder")
    assert targs[1] == WIN_PROJ


def test_the_case_the_user_gave_is_kept_in_the_folder(win):
    win.trusted["C:/Users/jo/Proj"] = True
    out = win.call("claude_sessions", action="start", host="win1", path=r"c:\Users\jo\Proj", prompt="los",
                   confirm=True)
    assert out["status"] == "ok" and out["path"] == "C:/Users/jo/Proj", out


def test_a_tilde_entry_on_a_windows_host_expands_to_the_profile(win):
    win.path.write_text(win.path.read_text(encoding="utf-8").replace(
        "settings:\n", "  deep:\n    host: win1\n    path: ~/dev/deep\n    description: Im Profil\nsettings:\n"),
        encoding="utf-8")
    win.trusted["C:/Users/jo/dev/deep"] = False
    out = win.call("claude_sessions", action="start", entry="deep", prompt="los")
    assert out["status"] == "confirm_needed" and out["path"] == "C:/Users/jo/dev/deep", out
    assert ("is_trusted", "win1", "C:/Users/jo/dev/deep") in {(n, h, p) for n, h, p, _ in win.reads}


@pytest.mark.parametrize("given", [
    # the profile, every spelling and case
    "C:/Users/jo", r"C:\Users\jo", "c:/Users/jo/", "/c/Users/jo", "C:/Users/jo/.", "C:/Users//jo",
    "c:/users/JO", r"C:\Users\jo\proj\..",
    # its parents
    "C:/Users", r"C:\Users", "/c/Users", "c:/USERS/", "C:/", "C:\\", "c:/", "/c", "/c/", r"C:\Users\jo\proj\..\..",
    r"C:\Users\jo\proj\..\..\..",
])
@pytest.mark.parametrize("confirm", [False, True])
def test_start_in_the_profile_or_above_it_is_rejected_in_every_spelling(win, given, confirm):
    win.trusted[given] = False
    out = win.call("claude_sessions", action="start", host="win1", path=given, prompt="los", confirm=confirm)
    assert out["status"] == "rejected", out
    assert "home" in out["error"].lower(), out
    assert win.log == [], win.names()


@pytest.mark.parametrize("given", ["C:/Users/jo2", "C:/Users/jo.bak/x", "C:/Users/joe", "C:/Users/jo/proj", "D:/Users/jo"])
def test_a_folder_beside_the_profile_or_below_it_is_no_home(win, given):
    win.trusted[given] = True
    out = win.call("claude_sessions", action="start", host="win1", path=given, prompt="los", confirm=True)
    assert out["status"] == "ok", out


def test_a_bare_tilde_on_a_windows_host_is_rejected_and_starts_nothing(win):
    out = win.call("claude_sessions", action="start", host="win1", path="~", prompt="los", confirm=True)
    assert out["status"] == "rejected", out
    assert win.log == []


@pytest.mark.parametrize("given", [
    "proj", r"dev\proj", "C:proj", r"\Users\jo\proj", r"\\server\share\proj", "//server/share/proj", "/srv/proj",
    "C:/..",
])
def test_start_on_a_windows_host_rejects_what_is_no_windows_folder_before_asking_the_host(win, given):
    out = win.call("claude_sessions", action="start", host="win1", path=given, prompt="los", confirm=True)
    assert out["status"] == "rejected", out
    assert win.log == [] and win.reads == [], (win.names(), win.reads)


# k77 step 7: claude is started natively on a Windows host, and a provider wrapper (`claude_with_*`) is a
# bash script plus a .cmd shim there, which the bootstrap cannot start. So the tool rejects the start
# before it asks the host anything; the message names the wrapper and Windows.


def _win_host_with_wrappers(win, default="claude"):
    registry.save_host(win.path, registry.Host(alias="win1", search_roots=["~/dev"], default_command=default,
                                               commands=["claude", "claude_with_minimax"], os="windows",
                                               bash=GIT_BASH))


def _says_wrappers_on_windows(out, command):
    text = out["error"]
    assert command in text and "windows" in text.lower() and "wrapper" in text.lower(), text


def test_a_wrapper_start_on_a_windows_host_is_rejected_and_nothing_reaches_the_host(win):
    _win_host_with_wrappers(win)
    out = win.call("claude_sessions", action="start", host="win1", path=WIN_PROJ, prompt="los",
                   command="claude_with_minimax", confirm=True)
    assert out["status"] == "rejected", out
    _says_wrappers_on_windows(out, "claude_with_minimax")
    assert win.log == [] and win.reads == [] and win.ssh == [], (win.names(), win.reads, win.ssh)


def test_a_wrapper_start_is_rejected_before_the_confirmation_too(win):
    _win_host_with_wrappers(win)
    win.trusted[WIN_PROJ] = False
    out = win.call("claude_sessions", action="start", host="win1", path=WIN_PROJ, prompt="los",
                   command="claude_with_minimax")
    assert out["status"] == "rejected", out
    assert win.log == [] and win.reads == []


def test_a_wrapper_that_is_the_hosts_default_command_is_rejected_on_windows_too(win):
    _win_host_with_wrappers(win, default="claude_with_minimax")
    out = win.call("claude_sessions", action="start", host="win1", path=WIN_PROJ, prompt="los", confirm=True)
    assert out["status"] == "rejected", out
    _says_wrappers_on_windows(out, "claude_with_minimax")
    assert win.log == []


def test_a_wrapper_start_on_a_posix_host_and_claude_on_windows_still_start(win):
    out = win.call("claude_sessions", action="start", host="box1", path="/home/tester/proj", prompt="los",
                   command="claude_with_minimax", confirm=True)
    assert out["status"] == "ok", out
    _win_host_with_wrappers(win)
    out = win.call("claude_sessions", action="start", host="win1", path=WIN_PROJ, prompt="los", command="claude",
                   confirm=True)
    assert out["status"] == "ok", out


@pytest.mark.parametrize("given", ["C:/Users/jo/proj", r"C:\Users\jo\proj"])
def test_start_with_a_drive_path_on_a_posix_host_is_still_rejected(win, given):
    out = win.call("claude_sessions", action="start", host="box1", path=given, prompt="los", confirm=True)
    assert out["status"] == "rejected", out
    assert win.log == [] and win.reads == []


def test_accept_entries_stores_windows_paths_in_the_one_form_and_rejects_the_rest(win):
    items = [{"name": "w1", "host": "win1", "path": r"C:\Users\jo\proj", "description": "d"},
             {"name": "w2", "host": "win1", "path": "/c/Users/jo/other/", "description": "d"},
             {"name": "w3", "host": "win1", "path": "dev/rel", "description": "d"},
             {"name": "w4", "host": "win1", "path": r"\\server\share\x", "description": "d"},
             {"name": "p1", "host": "box1", "path": "C:/Users/jo/proj", "description": "d"}]
    out = win.call("claude_hosts", action="accept_entries", entries=items, confirm=True)
    assert out["saved"] == ["w1", "w2"], out
    assert {r["name"] for r in out["rejected"]} == {"w3", "w4", "p1"}, out
    assert all(r["error"] for r in out["rejected"])
    entries = registry.load(win.path).entries
    assert entries["w1"].path == WIN_PROJ and entries["w2"].path == "C:/Users/jo/other"
    assert "p1" not in entries and "w3" not in entries


def test_a_windows_entry_finds_the_session_whose_cwd_claude_reports_with_backslashes(win):
    win.path.write_text(win.path.read_text(encoding="utf-8").replace(
        "settings:\n", "  wp:\n    host: win1\n    path: C:/Users/jo/proj\n    description: d\n"
        "  wt:\n    host: win1\n    path: ~/dev/tilde\n    description: d\nsettings:\n"), encoding="utf-8")
    here = SessionInfo(id="3f9a1c20", session_id=UUID_A, cwd=r"C:\Users\jo\proj", kind="background",
                       name="hermes-wp-1a2b", state="working", status="busy")
    tilde_here = SessionInfo(id="9d42e8a1", session_id=UUID_B, cwd=r"c:\Users\jo\dev\tilde", kind="background",
                             name="hermes-wt-3c4d", state="working", status="busy")
    elsewhere = SessionInfo(id="c07be455", session_id=UUID_X, cwd=r"C:\Users\jo\other", kind="interactive",
                            name="x", state="working", status="busy")
    win.sessions["win1"] = [here, tilde_here, elsewhere]
    out = win.call("claude_sessions", action="list", host="win1")
    [row] = out["hosts"]
    assert {s["id"]: s["entry"] for s in row["sessions"]} == {"3f9a1c20": "wp", "9d42e8a1": "wt",
                                                              "c07be455": None}, row
    out = win.call("claude_sessions", action="result", entry="wp")
    assert out["status"] == "ok", out
    [(args, _kw)] = win.calls("transcript.read_result")
    assert args[1] == here


# --- k64: the gate over a declared basis ----------------------------------------------------------
# Decision of k64 (hub, 2026-12-11): a session that asks shows the asks form in the listing (state
# blocked, status idle, no waitingFor). `send` to it with `interpreted` goes through and sets the marker
# "Hermes has answered since the session last ended a turn without a question" (plugin state, host + short
# id, any session `send` can reach). While the marker stands and the listing `send` reads shows the
# session asking again, only `basis: user_said` is accepted; any other basis is `rejected` (text: ask the
# user), nothing is sent. `send` clears the marker only when its listing shows the target FINISHED (a turn
# ended without a question: `done` and the like), not when it merely works or waits at a permission prompt;
# a send to a session that does not ask neither needs nor sets it. The tests see the marker only through `send`.

S_ASKING = replace(S_A, state="blocked", status="idle", waiting_for=None)   # the asks form
S_WORKING = S_A                                                              # working, busy
S_FINISHED = replace(S_A, state="done", status="idle", waiting_for=None)    # ended a turn, no question
S_PERMISSION = replace(S_A, state="blocked", status="idle", waiting_for="permission prompt")
ANSWER_WORDS = {"basis": "user_said", "user_words": "Nimm blau"}
GATE_REFUSAL = re.compile(r"\buser\b", re.I)


def send_to(env, listed, **fields):
    env.sessions["box1"] = [listed]
    return env.call("claude_sessions", action="send", entry="alpha", message="Nimm blau", **fields)


def delivered(env):
    return len(env.calls("messenger.start_delivery"))


def test_first_interpreted_answer_to_an_asking_session_goes_through(env):
    out = send_to(env, S_ASKING, **ASKED)
    assert out["status"] in ("sent", "replied"), out
    assert delivered(env) == 1


@pytest.mark.parametrize("fields", [ASKED, {"basis": "hermes"}], ids=["interpreted", "hermes"])
def test_a_second_non_user_answer_to_the_session_that_asks_again_is_rejected_and_sends_nothing(env, fields):
    """Fails when the gate is absent (the loop of the live run: the model sent the same answer three times)."""
    assert send_to(env, S_ASKING, **ASKED)["status"] in ("sent", "replied")
    out = send_to(env, S_ASKING, **fields)
    assert out["status"] == "rejected", out
    assert GATE_REFUSAL.search(out["error"]), "the error must send Hermes to the user: %r" % out["error"]
    assert delivered(env) == 1, "the rejected send delivered"
    assert len(env.calls("watcher.adopt")) <= 1, "the rejected send handed a messenger to the watcher"


def test_a_second_different_question_is_hit_by_the_gate_too(env):
    """The gate does not read the question: the asks form in the listing with the marker standing is
    enough, whichever question the session asks (the fake listing carries no question text at all)."""
    assert send_to(env, S_ASKING, **ASKED)["status"] in ("sent", "replied")
    other_question = replace(S_ASKING, name=S_ASKING.name, cwd=S_ASKING.cwd + "/")  # same session, listed again
    assert send_to(env, other_question, **ASKED)["status"] == "rejected"


def test_user_said_goes_through_the_gate_and_keeps_it_for_the_next_ask(env):
    assert send_to(env, S_ASKING, **ASKED)["status"] in ("sent", "replied")
    assert send_to(env, S_ASKING, **ANSWER_WORDS)["status"] in ("sent", "replied")
    assert delivered(env) == 2
    out = send_to(env, S_ASKING, **ASKED)  # user_said also sets the marker: the next re-ask needs user_said again
    assert out["status"] == "rejected", out
    assert delivered(env) == 2


def test_user_said_to_an_asking_session_with_a_fresh_marker_sets_it(env):
    """A user_said answer is the first answer here: the re-ask after it already needs user_said."""
    assert send_to(env, S_ASKING, **ANSWER_WORDS)["status"] in ("sent", "replied")
    assert send_to(env, S_ASKING, **ASKED)["status"] == "rejected"


def test_a_bad_basis_stays_the_old_rejection_and_reads_nothing(env):
    """A bad basis stays the old rejection (nothing read); the gate needs a listing, so it comes after."""
    out = send_to(env, S_ASKING, basis="interpreted")  # no user_words
    assert out["status"] == "rejected" and env.names() == []


def test_when_the_listing_shows_the_session_finished_an_interpreted_send_goes_through_and_clears_the_marker(env):
    assert send_to(env, S_ASKING, **ASKED)["status"] in ("sent", "replied")
    assert send_to(env, S_FINISHED, **ASKED)["status"] in ("sent", "replied")  # finished: no gate
    out = send_to(env, S_ASKING, **ASKED)  # a new question after a turn without one: interpreted again
    assert out["status"] in ("sent", "replied"), "the marker was not cleared by send: %r" % (out,)
    assert delivered(env) == 3


def test_a_send_to_a_session_that_does_not_ask_does_not_set_the_marker(env):
    """Fails when send sets the marker on every send: the first question would then be refused."""
    for listed in (S_WORKING, S_FINISHED, S_PERMISSION):
        assert send_to(env, listed, **ASKED)["status"] in ("sent", "replied", "not_sent")
    out = send_to(env, S_ASKING, **ASKED)
    assert out["status"] in ("sent", "replied"), out


@pytest.mark.parametrize("between", [S_WORKING, S_PERMISSION], ids=["working", "permission_prompt"])
def test_a_send_while_the_session_works_or_waits_for_a_permission_keeps_the_marker(env, between):
    """Only a finished turn clears the marker. Fails when send clears it on any non-asking listing: the
    session asks again after its working turn and Hermes could answer a third time."""
    assert send_to(env, S_ASKING, **ASKED)["status"] in ("sent", "replied")
    assert send_to(env, between, **ASKED)["status"] in ("sent", "replied", "not_sent")
    out = send_to(env, S_ASKING, **ASKED)
    assert out["status"] == "rejected", out


def test_a_not_sent_answer_to_an_asking_session_sets_no_marker(env):
    """Nothing reached the session, so Hermes has not answered: the next interpreted send goes through.
    Fails when the marker is set before the delivery is known."""
    env.delivery = Delivery(sent=False, reply=None, idle=False, error="SendMessage failed")
    assert send_to(env, S_ASKING, **ASKED)["status"] == "not_sent"
    env.delivery = None
    out = send_to(env, S_ASKING, **ASKED)
    assert out["status"] in ("sent", "replied"), out


def test_the_marker_is_per_session(env):
    other = replace(S_B, state="blocked", status="idle", waiting_for=None)
    env.sessions["box1"] = [S_ASKING, other]
    args = dict(action="send", entry="alpha", message="Nimm blau")
    assert env.call("claude_sessions", session=S_A.id, **args, **ASKED)["status"] in ("sent", "replied")
    assert env.call("claude_sessions", session=S_B.id, **args, **ASKED)["status"] in ("sent", "replied")
    assert env.call("claude_sessions", session=S_A.id, **args, **ASKED)["status"] == "rejected"


def test_the_marker_is_per_host(env):
    """The key is host + short id: the same short id on another host is another session."""
    a_on_box2 = replace(S_ASKING, cwd="/srv/dev/gamma")
    env.sessions["box1"] = [S_ASKING]
    env.sessions["box2"] = [a_on_box2]
    assert env.call("claude_sessions", action="send", entry="alpha", message="x", **ASKED)["status"] in ("sent", "replied")
    assert env.call("claude_sessions", action="send", entry="gamma", message="x", **ASKED)["status"] in ("sent", "replied")


def test_the_marker_the_watcher_module_sets_is_the_one_send_reads(env):
    """`send` and the watcher share one marker in the plugin state (interface: see test_watcher, k64)."""
    from claude_code_sessions import watcher
    watcher.mark_answered(env.hermes.state, "box1", S_ASKING.id)
    out = send_to(env, S_ASKING, **ASKED)
    assert out["status"] == "rejected", out
    assert delivered(env) == 0


# --- k50: the dialog shows the state at preview time; the handler must not act on another one ---------


def hand_approved(env, tool, **args):
    """The user said yes to the preview on file: the hook of a confirming call approves, nothing is looked up
    again (`call` would ask again first). The handler then runs on whatever the host says now."""
    env.pass_the_gate(tool, {**args, "confirm": True})
    return env.call_ungated(tool, **args, confirm=True)


def listed(id_, name, cwd):
    return SessionInfo(id=id_, session_id="00000000-0000-4000-8000-%012d" % int(id_[-4:]), cwd=cwd,
                       kind="interactive", name=name, state="blocked", status="idle")


@pytest.mark.parametrize("how", ["name", "entry", "path"])
@pytest.mark.parametrize("action", ["remove", "stop"])
def test_the_session_a_handle_points_at_may_not_change_between_the_dialog_and_the_yes(env, action, how):
    """Time of check, time of use: the dialog named session aaaa1111; when the yes arrives the same name (entry,
    folder) points at bbbb2222. The confirmed call must not touch bbbb2222: it asks again, with the new text."""
    env.sessions["box1"] = [listed("aaaa1111", "worker", "/srv/dev/alpha")]
    args = {"name": {"host": "box1", "session": "worker"},
            "entry": {"entry": "alpha"},
            "path": {"host": "box1", "path": "/srv/dev/alpha"}}[how]
    first = env.call_ungated("claude_sessions", action=action, **args)
    assert first["status"] == "confirm_needed" and "aaaa1111" in first["description"], first

    env.sessions["box1"] = [listed("bbbb2222", "worker", "/srv/dev/alpha")]
    out = hand_approved(env, "claude_sessions", action=action, **args)

    assert out["status"] == "confirm_needed", out
    assert "bbbb2222" in out["description"] and "aaaa1111" not in out["description"], out["description"]
    assert stopped_or_removed(env) == [], "the confirmed call acted on a session the dialog did not name"
    # the new description is a new preview: the next confirm can be approved, and then acts on bbbb2222
    done = env.call("claude_sessions", action=action, **args, confirm=True)
    assert done["status"] == "ok" and done["id"] == "bbbb2222", done


@pytest.mark.parametrize("action", ["remove", "stop"])
def test_the_session_of_the_dialog_is_acted_on_when_nothing_changed(env, action):
    env.sessions["box1"] = [listed("aaaa1111", "worker", "/srv/dev/alpha")]
    args = dict(host="box1", session="worker")
    env.call_ungated("claude_sessions", action=action, **args)
    out = hand_approved(env, "claude_sessions", action=action, **args)
    assert out["status"] == "ok" and out["id"] == "aaaa1111", out
    [(call_args, _kw)] = env.calls("sessions." + action)
    assert call_args[1] == "aaaa1111"


def test_start_may_not_trust_or_enable_what_the_dialog_did_not_name(env):
    """The dialog named the server atlas in a trusted folder. Before the yes the project gained `evil` and the
    folder lost its trust; the model passes back both servers. Nothing is trusted, enabled or started: the
    handler asks again, naming what is true now."""
    env.trusted[ALPHA] = True
    env.pending[ALPHA] = ["atlas"]
    first = env.call_ungated("claude_sessions", action="start", entry="alpha", prompt="los")
    assert first["status"] == "confirm_needed" and "atlas" in first["description"], first
    assert "evil" not in first["description"]

    env.trusted[ALPHA] = False
    env.pending[ALPHA] = ["atlas", "evil"]
    out = hand_approved(env, "claude_sessions", action="start", entry="alpha", prompt="los",
                        mcp_servers=["atlas", "evil"])

    assert out["status"] == "confirm_needed", out
    assert "evil" in out["description"] and out["trust"] is True, out
    assert env.log == [], "the handler wrote or started on a yes that did not cover it: %s" % env.names()


def test_start_that_asks_for_nothing_new_still_runs_with_the_servers_of_the_dialog(env):
    env.trusted[ALPHA] = False
    env.pending[ALPHA] = ["atlas"]
    env.call_ungated("claude_sessions", action="start", entry="alpha", prompt="los")
    out = hand_approved(env, "claude_sessions", action="start", entry="alpha", prompt="los", mcp_servers=["atlas"])
    assert out["status"] == "ok" and out["id"] == STARTED, out
    assert len(env.calls("claude_config.trust_folder")) == 1 and len(env.calls("sessions.start")) == 1


# --- k60: add and scan suggest at most 25 folders (docs/architecture.md 7 point 2) -------------
#
# Choices of the test writer (the worker takes them): the hint of a capped result is the key `hint`
# (text); `total` is always there (the hits after the project
# filter, before the cap); a result that is not capped has no `hint` key. `project` is a case-insensitive
# substring of the last path component, filtered in the plugin: scan_projects gets no new argument. An
# empty `project` counts as absent (like every optional text argument, `_text(required=False)`).

CAP = 25


def _hits(*paths):
    return [ProjectCandidate(path=p, claude_md_head="# " + p.rsplit("/", 1)[-1]) for p in paths]


def _numbered(n):
    return _hits(*("/srv/dev/proj%03d" % i for i in range(n)))


def _scan(env, hits, **args):
    env.projects["box2"] = hits
    return env.call("claude_hosts", action="scan", host="box2", **args)


def _add(env, hits, **args):
    env.commands["box3"] = ["claude"]
    env.projects["box3"] = hits
    return env.call("claude_hosts", action="add", host="box3", confirm=True, **args)


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
@pytest.mark.parametrize("n", [26, 30, 419])
def test_more_than_25_hits_are_capped_with_total_and_a_hint_that_names_the_way_on(env, run, n):
    out = run(env, _numbered(n))
    assert out["status"] == "ok", out
    assert [s["path"] for s in out["suggestions"]] == ["/srv/dev/proj%03d" % i for i in range(CAP)]
    assert out["total"] == n
    hint = out["hint"]
    assert re.search(r"\b%d\b" % (n - CAP), hint), "the count of the folders left out: %r" % hint
    for word in ("project", "host", "path", "start", "send", "accept_entries"):
        assert word in hint, "%r is missing from the hint: %r" % (word, hint)
    assert hint.index("accept_entries") > hint.index("send"), "host + path with start/send first, then accept_entries"


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
def test_suggestions_are_sorted_alphabetically_by_path_before_the_cap(env, run):
    shuffled = _numbered(30)[::-1]  # the scan finds them in any order; the last 5 by name must be cut
    out = run(env, shuffled)
    assert [s["path"] for s in out["suggestions"]] == ["/srv/dev/proj%03d" % i for i in range(CAP)]
    few = run(env, _hits("/srv/dev/zeta", "/srv/dev/alpha", "/srv/dev/mid"))
    assert [s["path"] for s in few["suggestions"]] == ["/srv/dev/alpha", "/srv/dev/mid", "/srv/dev/zeta"]


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
@pytest.mark.parametrize("n", [0, 1, 24, 25])
def test_up_to_25_hits_have_no_hint_and_a_total_of_their_own_count(env, run, n):
    out = run(env, _numbered(n))
    assert out["status"] == "ok", out
    assert len(out["suggestions"]) == n and out["total"] == n
    assert "hint" not in out, out


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
def test_project_matches_the_folder_name_case_insensitively_and_only_the_folder_name(env, run):
    hits = _hits("/srv/dev/c-Atlas", "/srv/dev/a-ATLAS", "/srv/dev/beta", "/srv/atlas/beta2", "/srv/dev/b-atlas")
    out = run(env, hits, project="aTlAs")
    assert [s["path"] for s in out["suggestions"]] == ["/srv/dev/a-ATLAS", "/srv/dev/b-atlas", "/srv/dev/c-Atlas"], out
    assert out["total"] == 3, "/srv/atlas/beta2 matches in its parent directory only and does not count"
    assert "hint" not in out


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
def test_project_filters_before_the_cap_so_total_is_the_filtered_count(env, run):
    hits = _hits(*("/srv/dev/needle%02d" % i for i in range(27)), *("/srv/dev/hay%02d" % i for i in range(40)))
    out = run(env, hits, project="Needle")
    assert out["total"] == 27, "total counts the hits after the filter, not the 67 found"
    assert len(out["suggestions"]) == CAP
    assert all("needle" in s["path"] for s in out["suggestions"])
    assert re.search(r"\b2\b", out["hint"]), out["hint"]
    narrow = run(env, hits, project="needle2")  # needle20..needle26
    assert narrow["total"] == 7 and len(narrow["suggestions"]) == 7 and "hint" not in narrow, narrow


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
def test_project_without_a_match_is_an_empty_ok_result(env, run):
    out = run(env, _numbered(30), project="nothing-like-it")
    assert out["status"] == "ok" and out["suggestions"] == [] and out["total"] == 0, out
    assert "hint" not in out


def test_project_stays_in_the_plugin_and_the_host_is_asked_as_before(env):
    _scan(env, _numbered(3), project="proj")
    [(args, kwargs)] = env.calls("discovery.scan_projects")
    assert (args[0].host, args[1]) == ("box2", ["~/dev"]) and kwargs == {}, (args, kwargs)
    _add(env, _numbered(3), project="proj")
    [(args, kwargs)] = env.calls("discovery.scan_projects")[1:]
    assert len(args) == 2 and kwargs == {}, "scan_projects gets no project argument: %s %s" % (args, kwargs)


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
def test_an_empty_project_counts_as_absent(env, run):
    out = run(env, _numbered(30), project="")
    assert out["status"] == "ok", out
    assert out["total"] == 30 and len(out["suggestions"]) == CAP and "hint" in out


def test_add_with_project_still_goes_through_the_confirm_gate(env, tmp_path):
    env.commands["box3"] = ["claude"]
    env.projects["box3"] = _numbered(30) + _hits("/srv/dev/atlas")
    plain = env.call_ungated("claude_hosts", action="add", host="box3", project="atlas")
    assert plain["status"] == "confirm_needed" and "box3" in plain["description"], plain
    assert env.log == [], "add with project but without confirm touched the machine: %s" % env.names()
    out = hand_approved(env, "claude_hosts", action="add", host="box3", project="atlas")
    assert out["status"] == "ok", out
    assert [s["path"] for s in out["suggestions"]] == ["/srv/dev/atlas"] and out["total"] == 1
    assert "box3" in registry.load(env.path).hosts, "the host is saved, the suggestions are not"
    assert set(registry.load(env.path).entries) == {"alpha", "beta", "gamma"}
    assert len(env.calls("discovery.scan_projects")) == 1


def test_the_hosts_schema_describes_project_for_add_and_scan_and_open_keeps_its_own(env):
    tools = importlib.import_module("claude_code_sessions.tools")
    props = tools.SCHEMAS["claude_hosts"]["parameters"]["properties"]
    assert props["project"]["type"] == "string"
    text = props["project"]["description"].lower()
    for word in ("add", "scan", "folder", "case"):
        assert word in text, "%r is missing from the project description of claude_hosts: %r" % (word, text)
    assert "open" in tools.SCHEMAS["claude_sessions"]["parameters"]["properties"]["project"]["description"]
    assert "25" in tools.SCHEMAS["claude_hosts"]["description"], "the cap belongs in the tool description"


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
def test_suggestions_are_sorted_by_casefolded_path_then_path(env, run):
    out = run(env, _hits("/srv/dev/Zeta", "/srv/dev/alpha", "/srv/dev/Stra\u00dfe", "/srv/dev/Alpha"))
    assert [s["path"] for s in out["suggestions"]] == \
        ["/srv/dev/Alpha", "/srv/dev/alpha", "/srv/dev/Stra\u00dfe", "/srv/dev/Zeta"], \
        "casefold first (Stra\u00dfe < Zeta), ties by plain path (Alpha < alpha)"


@pytest.mark.parametrize("run", [_scan, _add], ids=["scan", "add"])
def test_the_capped_hint_names_scan_as_the_way_to_narrow_with_project(env, run):
    hint = run(env, _numbered(30))["hint"]
    assert re.search(r"\bscan\b", hint), "the hint must name scan, so a model does not repeat add: %r" % hint
    assert hint.index("scan") < hint.index("accept_entries"), hint


def test_add_whose_scan_fails_has_no_suggestions_no_total_and_no_hint(env):
    env.commands["box3"] = ["claude"]
    env.raises["discovery.scan_projects"] = RemoteError("box3", "timeout", "abgebrochen")
    out = env.call("claude_hosts", action="add", host="box3", confirm=True, project="proj")
    assert out["status"] == "ok", out
    assert out["suggestions"] == [] and "scan_error" in out and "abgebrochen" in out["scan_error"], out
    assert "total" not in out and "hint" not in out, "the count is unknown when the scan did not run: %s" % out
    assert "box3" in registry.load(env.path).hosts


# --- k72: `model` on start -------------------------------------------------------------------------
# The choice of the test writer: the model that goes to the command is the `model` of the entry that
# `sessions.start` receives (the handler already hands it a copy of the entry, with the folder
# normalised); the entry in the registry file is never written.

def test_schema_of_start_describes_model():
    tools = importlib.import_module("claude_code_sessions.tools")
    props = tools.SCHEMAS["claude_sessions"]["parameters"]["properties"]
    assert "model" in props, "claude_sessions has no `model` argument"
    assert props["model"]["type"] == "string"
    assert "start" in props["model"]["description"].lower(), "the description must say it belongs to start"


@pytest.mark.parametrize("how, passed, expected", [
    ({"entry": "alpha"}, "haiku", "haiku"),                        # the entry has no model
    ({"entry": "beta"}, "sonnet", "sonnet"),                       # model wins over entry.model (haiku)
    ({"entry": "beta"}, None, "haiku"),                            # without model: the entry's, as today
    ({"entry": "beta"}, "", "haiku"),                              # empty counts as absent
    ({"entry": "alpha"}, None, None),                              # none at all: the command's own default
    ({"entry": "alpha"}, "", None),
    ({"host": "box2", "path": "/srv/dev/zeta"}, "opus", "opus"),   # a temporary entry
], ids=["no_entry_model", "model_wins", "entry_model", "empty_with_entry_model", "none", "empty", "temporary"])
def test_start_model_goes_to_the_command_and_into_the_result(env, how, passed, expected):
    extra = {} if passed is None else {"model": passed}
    out = env.call("claude_sessions", action="start", prompt="los", **how, **extra)
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("sessions.start")
    assert args[1].model == expected
    assert "model" in out and out["model"] == expected, out


def test_start_with_model_leaves_the_registry_entry_alone(env):
    before = env.path.read_text(encoding="utf-8")
    out = env.call("claude_sessions", action="start", entry="beta", prompt="los", model="sonnet")
    assert out["status"] == "ok", out
    [(args, _kw)] = env.calls("sessions.start")
    assert args[1].model == "sonnet", "the start did not take the model it was given"
    assert env.path.read_text(encoding="utf-8") == before
    assert registry.load(env.path).entries["beta"].model == "haiku"


@pytest.mark.parametrize("bad", ["-x", "--model", "--dangerously-skip-permissions", "a b", "a;b", "x$(y)", "a`b`",
                                 "opus\nsonnet", "mod\u00e9l", "a'b"])
def test_start_rejects_a_bad_model_before_any_call(env, bad):
    before = env.path.read_text(encoding="utf-8")
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", model=bad)
    assert out["status"] == "rejected" and out["error"], out
    assert env.log == [], "a bad model did something: %s" % env.names()
    assert env.reads == [] and env.ssh == [], "a bad model reached the host: %s %s" % (env.reads, env.ssh)
    assert env.path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("model", ["haiku", "claude-sonnet-4-5", "opus[1m]", "anthropic/claude.v2:beta"])
def test_start_accepts_what_the_entry_field_accepts(env, model):
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", model=model)
    assert out["status"] == "ok" and out["model"] == model, out


def test_start_that_needs_a_yes_works_with_model_in_preview_and_confirm(env):
    """k50: preview and confirm carry the same args; `model` is one of them."""
    first = env.call_ungated("claude_sessions", action="start", entry="gamma", prompt="Raeum auf", model="haiku")
    assert first["status"] == "confirm_needed", first
    assert env.log == [], "start in bypassPermissions without confirm did: %s" % env.names()
    out = env.call("claude_sessions", action="start", entry="gamma", prompt="Raeum auf", model="haiku", confirm=True)
    assert out["status"] == "ok" and out["model"] == "haiku", out
    [(args, kw)] = env.calls("sessions.start")
    assert args[1].model == "haiku" and kw["permission_mode"] == "bypassPermissions"


# --- k102: follow and unfollow a session Hermes did not start (architecture 6.8, k39 of the hub) --------
#
# The test writer's choices (the worker builds to the card's interface):
# - `follow` and `unfollow` act through `watcher.follow/unfollow/tracking` (real here, on the fake
#   state); `watcher.ensure` is the recording fake, so "the watcher is ensured" is `calls("watcher.ensure")`.
# - The only calls on the host are `sessions.list_sessions` (and `watcher.ensure`): nothing is stopped,
#   started, removed or read from `claude logs` (`only_listing`).
# - A foreign session outside every entry (S_OUT, folder /srv/scratch) gets a temporary entry from its
#   folder: record entry host box1, path = the session's folder; the registry file stays unchanged.
# - `unfollow` of a session nobody follows is `ok` with `tracking: "foreign"` (a non-event with a note);
#   of an own session `rejected`. The doubt of a followed session that `claude_inbox answer` refuses is
#   discarded like a foreign one's (my reading of "rejected, like a foreign one").

FOLLOW_ONLY_LISTS = {"sessions.list_sessions", "watcher.ensure"}


def followed_record(env, host, short_id, path="/srv/scratch", session_id=None, working=True, origin=KEY):
    """A session this Hermes follows on `host`, put into the watcher state by hand."""
    from claude_code_sessions import watcher
    all_tracked = env.hermes.state.get(watcher._SESSIONS_KEY, None) or {}
    all_tracked.setdefault(host, {})[short_id] = {
        "entry": {"name": "scratch", "host": host, "path": path, "description": ""},
        "task": "", "origin": origin, "session_id": session_id, "working": working, "followed": True}
    env.hermes.state.set(watcher._SESSIONS_KEY, all_tracked)


def state_record(env, host, short_id):
    from claude_code_sessions import watcher
    record = watcher._tracked(env.hermes.state, host).get(short_id)
    return None if record is None else dict(record)


def state_snapshot(env):
    import copy
    from claude_code_sessions import watcher
    return copy.deepcopy(env.hermes.state.get(watcher._SESSIONS_KEY, None))


def rejected_on_its_merits(out):
    """`rejected` for a reason of the action, not the dispatcher's refusal of an action it does not offer."""
    assert out["status"] == "rejected", out
    assert isinstance(out.get("error"), str) and out["error"], out
    assert not re.search(r"action .* is unknown", out["error"]), "the dispatcher does not know the action: %s" % out["error"]


def only_listing(env):
    assert set(env.names()) <= FOLLOW_ONLY_LISTS, "follow/unfollow did more than list: %s" % env.names()


def test_follow_takes_a_foreign_session_by_host_and_short_id(env):
    env.sessions["box1"] = [S_OUT]
    out = env.call("claude_sessions", action="follow", host="box1", session=S_OUT.id)
    assert out["status"] == "ok", out
    assert (out["host"], out["id"], out["name"], out["tracking"]) == ("box1", S_OUT.id, S_OUT.name, "followed")
    assert isinstance(out["note"], str) and out["note"]
    record = state_record(env, "box1", S_OUT.id)
    assert record is not None and record["followed"] is True, record
    assert record["origin"] == KEY, "the conversation of the call is the origin"
    assert record["session_id"] == UUID_X
    assert record["working"] is True and record["task"] == ""
    assert (record["entry"]["host"], record["entry"]["path"]) == ("box1", S_OUT.cwd)
    assert file_unchanged(env), "a folder outside every entry was saved as an entry"
    only_listing(env)


@pytest.mark.parametrize("handle", ["name", "uuid"])
def test_follow_resolves_name_or_uuid_to_the_short_id(env, handle):
    env.sessions["box1"] = [S_OUT, S_A]
    wanted = {"name": S_OUT.name, "uuid": S_OUT.session_id}[handle]
    out = env.call("claude_sessions", action="follow", host="box1", session=wanted)
    assert out["status"] == "ok" and out["id"] == S_OUT.id, out
    assert state_record(env, "box1", S_OUT.id)["followed"] is True


def test_follow_by_entry_uses_that_entry(env):
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action="follow", entry="alpha")
    assert out["status"] == "ok" and out["tracking"] == "followed", out
    record = state_record(env, "box1", S_A.id)
    assert record["entry"]["name"] == "alpha" and record["entry"]["path"] == "/srv/dev/alpha"


def test_follow_by_host_and_a_folder_outside_every_entry(env):
    env.sessions["box1"] = [S_A, S_OUT]
    out = env.call("claude_sessions", action="follow", host="box1", path="/srv/scratch")
    assert out["status"] == "ok" and out["id"] == S_OUT.id, out
    assert state_record(env, "box1", S_OUT.id)["entry"]["path"] == "/srv/scratch"
    assert state_record(env, "box1", S_A.id) is None
    assert file_unchanged(env)


def test_follow_ensures_the_watcher_of_that_host_after_the_record_is_in_the_state(env, monkeypatch):
    """A watcher started before the record would find nothing to watch and end at once."""
    from claude_code_sessions import watcher
    seen = []

    def ensure(hermes, remote):
        seen.append((hermes, remote.host, state_record(env, remote.host, S_OUT.id)))
        done = Future()
        done.set_result(None)
        return done

    monkeypatch.setattr(watcher, "ensure", ensure)
    env.sessions["box1"] = [S_OUT]
    env.call("claude_sessions", action="follow", host="box1", session=S_OUT.id)
    [(hermes, host, record)] = seen
    assert hermes is env.hermes and host == "box1"
    assert record is not None and record["followed"] is True, "ensure ran before the session was recorded"


def test_follow_takes_the_conversation_of_the_call_as_origin(env):
    env.sessions["box1"] = [S_OUT]
    env.hermes.key = "agent:main:local:dm:9a2e"
    env.call("claude_sessions", action="follow", host="box1", session=S_OUT.id)
    assert state_record(env, "box1", S_OUT.id)["origin"] == "agent:main:local:dm:9a2e"


def test_follow_asks_for_no_confirm_and_asks_nothing_on_the_host(env):
    env.sessions["box1"] = [S_OUT]
    for extra in ({}, {"confirm": True}):
        out = env.call("claude_sessions", action="follow", host="box1", session=S_OUT.id, **extra)
        assert out["status"] == "ok", out
    only_listing(env)
    assert stopped_or_removed(env) == [] and env.calls("sessions.start") == []


def test_follow_of_an_own_session_changes_nothing(env):
    env.sessions["box1"] = [S_A]
    track_record(env, "box1", S_A.id)
    before = state_snapshot(env)
    out = env.call("claude_sessions", action="follow", host="box1", session=S_A.id)
    assert out["status"] == "ok" and out["tracking"] == "own", out
    assert isinstance(out["note"], str) and out["note"]
    assert state_snapshot(env) == before
    assert "followed" not in state_record(env, "box1", S_A.id)


def test_follow_of_a_followed_session_moves_its_reports_to_this_conversation(env):
    env.sessions["box1"] = [S_OUT]
    followed_record(env, "box1", S_OUT.id, session_id=UUID_X, origin="agent:main:local:dm:old0")
    out = env.call("claude_sessions", action="follow", host="box1", session=S_OUT.id)
    assert out["status"] == "ok" and out["tracking"] == "followed", out
    record = state_record(env, "box1", S_OUT.id)
    assert record["origin"] == KEY and record["followed"] is True and record["working"] is True


FINISHED_FORMS = {
    "done": replace(S_OUT, state="done", status=None, waiting_for=None),
    "failed": replace(S_OUT, state="failed", status="idle", waiting_for=None),
    "interactive_idle": replace(S_OUT, state=None, status="idle", waiting_for=None),
}


@pytest.mark.parametrize("form, shown", [("done", "done"), ("failed", "failed"), ("interactive_idle", "idle")])
def test_follow_of_a_finished_session_is_rejected_with_its_state_and_a_hint_to_result(env, form, shown):
    """6.8: refused with the session's state and the pointer to `result`; nothing recorded, no watcher."""
    env.sessions["box1"] = [FINISHED_FORMS[form]]
    out = env.call("claude_sessions", action="follow", host="box1", session=S_OUT.id)
    rejected_on_its_merits(out)
    assert shown in out["error"] and "result" in out["error"], out["error"]
    assert state_record(env, "box1", S_OUT.id) is None
    assert env.calls("watcher.ensure") == [], "a watcher was started for nothing"


def test_follow_of_a_session_the_host_does_not_list_is_not_found(env):
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action="follow", host="box1", session="c07be455")
    assert out["status"] == "not_found", out
    assert state_record(env, "box1", "c07be455") is None and env.calls("watcher.ensure") == []


@pytest.mark.parametrize("args", [{"host": "nowhere", "session": S_OUT.id}, {"entry": "nowhere"}])
def test_follow_of_an_unknown_host_or_entry_is_not_found(env, args):
    out = env.call("claude_sessions", action="follow", **args)
    assert out["status"] == "not_found", out
    assert env.calls("watcher.ensure") == []


def test_follow_without_host_and_session_is_rejected(env):
    out = env.call("claude_sessions", action="follow")
    rejected_on_its_merits(out)
    assert env.calls("watcher.ensure") == []


def test_unfollow_removes_a_followed_session_and_stops_nothing(env):
    env.sessions["box1"] = [S_OUT]
    followed_record(env, "box1", S_OUT.id)
    out = env.call("claude_sessions", action="unfollow", host="box1", session=S_OUT.id)
    assert out["status"] == "ok" and out["tracking"] == "foreign", out  # the relation after the call, as list shows it
    assert state_record(env, "box1", S_OUT.id) is None
    assert stopped_or_removed(env) == []
    only_listing(env)


@pytest.mark.parametrize("handle", ["name", "uuid"])
def test_unfollow_resolves_name_or_uuid(env, handle):
    env.sessions["box1"] = [S_OUT]
    followed_record(env, "box1", S_OUT.id)
    wanted = {"name": S_OUT.name, "uuid": S_OUT.session_id}[handle]
    out = env.call("claude_sessions", action="unfollow", host="box1", session=wanted)
    assert out["status"] == "ok" and out["id"] == S_OUT.id and out["tracking"] == "foreign", out
    assert state_record(env, "box1", S_OUT.id) is None


def test_unfollow_of_a_session_nobody_follows_is_a_non_event(env):
    env.sessions["box1"] = [S_OUT]
    track_record(env, "box1", S_A.id)
    before = state_snapshot(env)
    out = env.call("claude_sessions", action="unfollow", host="box1", session=S_OUT.id)
    assert out["status"] == "ok" and out["tracking"] == "foreign", out
    assert isinstance(out["note"], str) and out["note"]
    assert state_snapshot(env) == before
    assert stopped_or_removed(env) == []


def test_unfollow_of_an_own_session_is_rejected_and_keeps_its_record(env):
    env.sessions["box1"] = [S_A]
    track_record(env, "box1", S_A.id)
    before = state_snapshot(env)
    out = env.call("claude_sessions", action="unfollow", host="box1", session=S_A.id)
    rejected_on_its_merits(out)
    assert state_snapshot(env) == before
    assert stopped_or_removed(env) == []


def test_unfollow_of_a_followed_session_leaves_the_others(env):
    env.sessions["box1"] = [S_OUT, S_A]
    followed_record(env, "box1", S_OUT.id)
    track_record(env, "box1", S_A.id)
    env.call("claude_sessions", action="unfollow", host="box1", session=S_OUT.id)
    assert state_record(env, "box1", S_OUT.id) is None
    assert state_record(env, "box1", S_A.id) is not None


def test_list_says_for_each_session_whether_it_is_own_followed_or_foreign(env):
    env.sessions["box1"] = [S_A, S_B, S_OUT]
    track_record(env, "box1", S_A.id)
    followed_record(env, "box1", S_B.id, path="/srv/dev/alpha")
    out = env.call("claude_sessions", action="list")
    [row] = [r for r in out["hosts"] if r["host"] == "box1"]
    assert {s["id"]: s["tracking"] for s in row["sessions"]} == {
        S_A.id: "own", S_B.id: "followed", S_OUT.id: "foreign"}


def test_list_ensures_the_watcher_of_a_host_whose_only_working_record_is_followed(env):
    followed_record(env, "box1", S_OUT.id)
    env.call("claude_sessions", action="list")
    assert ensured_hosts(env) == ["box1"]


def test_stop_of_a_followed_session_still_needs_the_users_yes(env):
    env.sessions["box1"] = [S_OUT]
    followed_record(env, "box1", S_OUT.id)
    out = env.call("claude_sessions", action="stop", host="box1", session=S_OUT.id)
    assert out["status"] == "confirm_needed", out
    assert out["id"] == S_OUT.id
    assert stopped_or_removed(env) == [], "claude stop ran for a session Hermes did not start"


def test_stop_of_a_followed_session_with_confirm_stops_it(env):
    env.sessions["box1"] = [S_OUT]
    followed_record(env, "box1", S_OUT.id)
    out = env.call("claude_sessions", action="stop", host="box1", session=S_OUT.id, confirm=True)
    assert out["status"] == "ok", out
    assert [a[1] for a, _k in env.calls("sessions.stop")] == [S_OUT.id]


def test_inbox_answer_rejects_a_doubt_of_a_followed_session(env):
    """6.8: a followed session never owns requests; an old doubt of it is refused like a foreign one's."""
    followed_record(env, "box1", S_A.id, path="/srv/dev/alpha", session_id=UUID_A)
    env.events[:] = [dict(DOUBT)]
    out = env.call("claude_inbox", action="answer", id="ev-1", decision="allow", **ASKED)
    assert out["status"] == "rejected", out
    assert isinstance(out.get("error"), str) and "box1" in out["error"] and S_A.id in out["error"], out
    assert env.calls("permissions.answer") == [], "a followed session's request was answered"
    assert judge.decisions(env.hermes.state) == []
    assert env.events == [], "the doubt that can never be answered here stayed in the inbox"


# --- k82: a session that died right after its start is not reported `ok` ------------------------
#
# RECORDED on Linux with Claude Code 2.1.354: `claude --bg --settings <missing file>` exits 0 and
# prints `backgrounded · <id> · <name>`; from that moment on `claude logs <id>` exits 1 with the
# text below and nothing on stdout, `claude agents --json` (what the plugin lists) no longer shows
# the id, and only `claude agents --json --all` does, with `state: failed`. The words "Settings file
# not found" are not in any of that output (only in Claude Code's own ~/.claude/jobs/<id>/state.json).

HEALTHY = SessionInfo(id=STARTED, session_id=UUID_X, cwd="/srv/dev/alpha", kind="background",
                      name="hermes-alpha-9f9f", state="working", status="busy")
DEAD_LOGS_STDERR = ("Couldn't read logs for 4d925968 \u2014 session not found \u2014 it may have "
                    "already ended")
# The k82 finding on the Windows VM names this line; how `claude logs` showed it there was not recorded.
SETTINGS_LINE = "Error: Settings file not found: /home/tester/.local/state/x/hook-settings.json"


def _start_alpha(env):
    return env.call("claude_sessions", action="start", entry="alpha", prompt="Mach die Tests gruen")


def _assert_dead_start(env, out):
    assert out["status"] == "error", "a dead session is reported as %r: %s" % (out["status"], out)
    assert STARTED in json.dumps(out), "the dead session is not named: %s" % out
    assert env.calls("watcher.track") == [], "a dead session is tracked by the watcher"


def test_start_of_a_session_that_died_before_init_is_an_error_and_is_not_tracked(env):
    env.raises["sessions.read_logs"] = SessionError(
        "claude logs %s failed on box1: %s" % (STARTED, DEAD_LOGS_STDERR))
    env.sessions["box1"] = []  # the plain listing no longer shows it
    out = _start_alpha(env)
    _assert_dead_start(env, out)
    assert "already ended" in out["error"], "what `claude logs` said is not passed on: %s" % out["error"]


def test_start_whose_logs_show_the_missing_settings_file_is_an_error_naming_it(env):
    env.logs[STARTED] = "\x1b[2J" + SETTINGS_LINE + "\n"
    env.sessions["box1"] = []
    out = _start_alpha(env)
    _assert_dead_start(env, out)
    assert "Settings file not found" in out["error"], out["error"]


def test_a_healthy_start_makes_no_extra_listing_call(env):
    env.sessions["box1"] = [HEALTHY]
    out = _start_alpha(env)
    assert out["status"] == "ok", out
    names = env.names()
    assert "sessions.list_sessions" not in names[names.index("sessions.start"):], names


@pytest.mark.parametrize("logs", ["", "\x1b[2J> Fix the error: " + SETTINGS_LINE + "\n\u25cf Reading file\n"],
                         ids=["empty_logs", "phrase_in_the_prompt"])
def test_start_of_a_listed_session_is_ok_whatever_its_logs_hold(env, logs):
    """Guard (green before the fix): empty logs, or a task that quotes the error, are no death."""
    env.sessions["box1"] = [HEALTHY]
    env.logs[STARTED] = logs
    out = _start_alpha(env)
    assert out["status"] == "ok" and len(env.calls("watcher.track")) == 1, out


def test_start_stays_ok_when_neither_logs_nor_listing_can_be_read(env):
    """Guard (green before the fix): nothing is known about the session, so it is not called dead."""
    env.raises["sessions.read_logs"] = SessionError("claude logs 4d925968 failed on box1: gone")
    env.sessions["box1"] = SessionError("claude agents --json failed on box1: boom")
    out = _start_alpha(env)
    assert out["status"] == "ok" and len(env.calls("watcher.track")) == 1, out


# --- k58 (b): send looks at the listing once when its reply window passes without a reply -----------


def _send_and_then(env, monkeypatch, listed_after, closes_with=None):
    """`send` to S_A; after the reply window the host lists `listed_after`; `close` yields `closes_with`."""
    env.sessions["box1"] = [S_A]
    env.delivery = None
    start = messenger.start_delivery  # the env's fake

    def start_delivery(*args, **kw):
        handle = start(*args, **kw)

        def wait(seconds):
            handle.waits.append(seconds)
            env.sessions["box1"] = listed_after
            return None

        def close():
            handle.closed = True
            return closes_with or Delivery(sent=True, reply=None, idle=False, error=None)

        handle.wait, handle.close = wait, close
        return handle

    monkeypatch.setattr(messenger, "start_delivery", start_delivery)
    return env.call("claude_sessions", action="send", entry="alpha", message="Stand?", **ASKED)


def _listings_after_the_messenger_started(env):
    names = env.names()
    return names[names.index("messenger.start_delivery"):].count("sessions.list_sessions")


def test_send_says_the_target_is_gone_and_closes_the_messenger(env, monkeypatch):
    out = _send_and_then(env, monkeypatch, [S_B])
    assert _listings_after_the_messenger_started(env) == 1, env.names()
    assert env.calls("watcher.adopt") == [], "a messenger for a gone session is handed to the watcher"
    assert env.handles[0].closed, "the messenger was not closed"
    assert out["status"] == "sent" and out["id"] == S_A.id, out
    assert re.search(r"gone|no longer", out.get("note", "")), \
        "the note does not say the session is gone: %s" % out


def test_send_takes_the_reply_that_arrived_although_the_target_is_gone(env, monkeypatch):
    reply = Delivery(sent=True, reply=Reply(name=S_A.name, body="Tests sind gruen", msg_id="m1"),
                     idle=False, error=None)
    out = _send_and_then(env, monkeypatch, [], closes_with=reply)
    assert env.calls("watcher.adopt") == []
    assert out["status"] == "replied" and out["reply"] == "Tests sind gruen", out


def test_send_to_a_gone_target_whose_send_was_never_confirmed_is_not_sent_with_the_reason(env, monkeypatch):
    unsent = Delivery(sent=False, reply=None, idle=False, error="SendMessage to hermes-alpha-1a2b failed")
    out = _send_and_then(env, monkeypatch, [], closes_with=unsent)
    assert env.calls("watcher.adopt") == [] and env.handles[0].closed
    assert out["status"] == "not_sent", out
    assert re.search(r"gone|no longer", out["error"]), "the reason is missing: %s" % out
    assert unsent.error in out["error"], "the messenger's own error is lost: %s" % out


@pytest.mark.parametrize("listed_after", [[S_A], SessionError("claude agents --json failed on box1: boom")],
                         ids=["still_listed", "listing_fails"])
def test_send_adopts_as_before_unless_the_listing_shows_the_target_gone(env, monkeypatch, listed_after):
    """Guard (green before the fix)."""
    out = _send_and_then(env, monkeypatch, listed_after)
    assert out["status"] == "sent", out
    assert len(env.calls("watcher.adopt")) == 1 and not env.handles[0].closed


# --- k51: result takes host + session like stop and remove ------------------------------------------


@pytest.mark.parametrize("session, handle", [(S_A, S_A.id), (S_A, S_A.name), (S_A, UUID_A), (S_OUT, S_OUT.id)],
                         ids=["short_id", "name", "uuid", "outside_every_entry"])
def test_result_by_host_and_session(env, session, handle):
    env.sessions["box1"] = [S_A, S_B, S_OUT]
    out = env.call("claude_sessions", action="result", host="box1", session=handle)
    assert out["status"] == "ok", out
    assert (out["host"], out["id"], out["name"]) == ("box1", session.id, session.name)
    assert out["replies"] == ["erste Antwort", "letzte Antwort"]
    [(args, _kw)] = env.calls("transcript.read_result")
    assert args[0].host == "box1" and args[1] == session


@pytest.mark.parametrize("handle", ["0badc0de", "no-such-name", UUID_B],
                         ids=["short_id", "name", "uuid"])
def test_result_of_a_session_the_host_does_not_list_is_not_found(env, handle):
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action="result", host="box1", session=handle)
    assert out["status"] == "not_found", out
    assert env.calls("transcript.read_result") == []


def test_result_with_a_host_alone_is_rejected_and_names_the_ways(env):
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action="result", host="box1")
    assert out["status"] == "rejected", out
    for way in ("entry", "path", "session"):
        assert way in out["error"], "the text does not name %r: %s" % (way, out["error"])
    assert env.calls("transcript.read_result") == []


def test_result_by_host_and_path_stays(env):
    """Guard (green before the fix)."""
    env.sessions["box1"] = [S_A, S_B]
    out = env.call("claude_sessions", action="result", host="box1", path="/srv/dev/alpha", session=S_B.id)
    assert out["status"] == "ok" and out["id"] == S_B.id, out


# --- k98: the start dialog names the start command and the model ------------------------------------


def _start_dialog(env, **args):
    out = env.call("claude_sessions", action="start", prompt="Raeum auf", **args)
    assert out["status"] == "confirm_needed", out
    assert env.log == []
    return out["description"]


@pytest.mark.parametrize("args, command, model", [
    ({"entry": "beta", "permission_mode": "bypassPermissions"}, "claude_with_minimax", "haiku"),
    ({"entry": "alpha", "permission_mode": "bypassPermissions", "command": "claude_with_minimax"},
     "claude_with_minimax", None),
    ({"entry": "alpha", "permission_mode": "bypassPermissions", "model": "opus"}, "claude", "opus"),
    ({"entry": "alpha", "permission_mode": "bypassPermissions"}, "claude", None),
    ({"entry": "beta", "permission_mode": "bypassPermissions", "model": "sonnet"},
     "claude_with_minimax", "sonnet"),
], ids=["from_the_entry", "from_the_call", "model_from_the_call", "plain_claude", "call_model_wins"])
def test_start_dialog_names_the_command_and_the_model_when_set(env, args, command, model):
    text = _start_dialog(env, **args)
    assert re.search(r"(?<![\w-])%s(?![\w-])" % command, text), "the command is not named: %s" % text
    if model is None:
        assert not re.search(r"\bmodel\b", text, re.I), "a model is named though none is set: %s" % text
    else:
        assert re.search(r"(?<![\w-])%s(?![\w-])" % model, text), "the model is not named: %s" % text


def test_start_dialog_for_an_untrusted_folder_names_the_command_too(env):
    env.trusted["/srv/dev/beta"] = False
    text = _start_dialog(env, entry="beta")
    assert "claude_with_minimax" in text and "haiku" in text, text


# --- k75: a send that names no session does not reach another conversation's session ---------------
# A send by entry alone means "the session I know of there". A session Hermes started for another
# conversation can have taken that place since: it gets the message only when it is named.

OTHER_CONVERSATION = "agent:main:local:dm:9a2e"
_real_track = importlib.import_module("claude_code_sessions.watcher").track   # `env` fakes the module's


def started_for(env, origin, followed=False):
    """The watcher's record of S_A on box1, as `start` (or `follow`) leaves it."""
    entry = Entry(name="alpha", host="box1", path="/srv/dev/alpha", description="d")
    if followed:
        importlib.import_module("claude_code_sessions.watcher").follow(
            env.hermes.state, "box1", S_A.id, entry=entry, session_id=UUID_A, origin=origin)
    else:
        _real_track(env.hermes.state, "box1", S_A.id, entry=entry, task="t", origin=origin)
    env.sessions["box1"] = [S_A]


def send_alpha(env, place=None, **fields):
    return env.call("claude_sessions", action="send", message="Stand?",
                    **(place or {"entry": "alpha"}), **fields, **ASKED)


@pytest.mark.parametrize("place", [{"entry": "alpha"}, {"host": "box1", "path": "/srv/dev/alpha"}],
                         ids=["entry", "host_path"])
def test_send_without_session_does_not_reach_a_session_started_for_another_conversation(env, place):
    started_for(env, OTHER_CONVERSATION)
    out = send_alpha(env, place)
    assert out["status"] == "ambiguous", out
    assert [s["id"] for s in out["sessions"]] == [S_A.id], out
    assert env.calls("messenger.start_delivery") == [], "a messenger was started"


@pytest.mark.parametrize("origin, followed", [(KEY, False), ("", False), (OTHER_CONVERSATION, True)],
                         ids=["own", "unknown_origin", "followed"])
def test_send_without_session_still_reaches(env, origin, followed):
    """Guard."""
    started_for(env, origin, followed)
    out = send_alpha(env)
    assert out["status"] in ("sent", "replied", "not_sent"), out
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert args[1] == S_A.name


@pytest.mark.parametrize("session", [S_A.id, S_A.name], ids=["by_id", "by_name"])
def test_send_reaches_another_conversations_session_that_is_named(env, session):
    """Guard."""
    started_for(env, OTHER_CONVERSATION)
    out = send_alpha(env, session=session)
    assert out["status"] in ("sent", "replied", "not_sent"), out
    [(args, _kw)] = env.calls("messenger.start_delivery")
    assert args[1] == S_A.name


def test_result_without_session_still_reads_another_conversations_session(env):
    """Guard: reading changes nothing on the session."""
    started_for(env, OTHER_CONVERSATION)
    out = env.call("claude_sessions", action="result", entry="alpha")
    assert out["status"] == "ok" and out["id"] == S_A.id, out

"""k25: the `ssh_command` setting reaches every ssh call; `plugin.yaml` shows only what the code reads.

Decisions of the hub (k25, Nachtrag 3), not of the test writer: `ssh_command` is wired (a list,
default ["ssh"]; on Windows the user points it at e.g. Windows' OpenSSH), `registry_path` is
dropped from `config_schema` (the registry is fixed at `<HERMES_HOME>/claude-code-sessions.yaml`).

API the worker must provide (my shape, named here as the other tests do):
- `HermesHost.ssh_command() -> tuple[str, ...]`: the setting `ssh_command` read through
  `ctx.get_config("ssh_command", ["ssh"])`. A value that is not a non-empty list of non-empty
  strings (a bare string, an empty list, an empty or non-string element, None) gives ("ssh",) and
  one warning on the `claude_code_sessions` logger, as `config()` does for the intervals.
- `register(ctx)` builds every `Remote` with `ssh=hermes.ssh_command()`; the argv of every ssh
  call then starts with the configured words, before the fixed `-o BatchMode=yes ...`.
  Nothing in the plugin builds a Remote another way (watcher and messenger get theirs from
  `Deps.remote`, i.e. from `register`).
"""
import json
import logging
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from fakes import FAKE_SSH, FAKE_SSH_WORDS, posix_only

REPO = Path(__file__).resolve().parents[2]
HOST = "box1"
ON_PATH = posix_only("a symlink named ssh to the shebang script found on the PATH: Windows starts no script by its name")


class Ctx:
    """The ctx surface `register` and HermesHost use; records tools and the settings read."""
    plugin_id = "claude-code-sessions"

    def __init__(self, settings=None):
        self.settings = settings or {}
        self.read = []
        self.tools = {}
        self.unload = []
        self.hooks = {}   # k50: register() also registers the pre_tool_call hook of the confirmation gate
        self.commands = {}   # k111: register() also registers the slash command (signature as at the Hermes pin)

    def register_hook(self, name, callback):
        self.hooks.setdefault(name, []).append(callback)

    def register_command(self, name, handler, description="", args_hint="", argument_mode=None, busy_policy=None):
        self.commands[name] = handler

    def get_config(self, key, default=None):
        self.read.append(key)
        return self.settings.get(key, default)

    def on_unload(self, callback):
        self.unload.append(callback)

    def register_auxiliary_task(self, key, **kw):
        pass

    def register_skill(self, *a, **kw):
        pass

    def register_tool(self, name, toolset, schema, handler, **kw):
        self.tools[name] = handler

    state = SimpleNamespace(get=lambda *a, **k: None, set=lambda *a, **k: None)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A throwaway Hermes home and HOME: neither the maintainer's home nor login files are touched."""
    hermes_home = tmp_path / "hermes"
    hermes_home.mkdir()
    user_home = tmp_path / "home"
    user_home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    return hermes_home


@pytest.fixture
def ctxs():
    made = []

    def make(settings=None):
        ctx = Ctx(settings)
        made.append(ctx)
        return ctx

    yield make
    for ctx in made:  # no loop thread outlives the test
        for callback in ctx.unload:
            callback()


def logged_calls(home):
    log = home.parent / "ssh.log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def scan_through_tools(ctx, home):
    """Register the plugin on `ctx`, then run `claude_hosts scan` for a saved host: one ssh call at least."""
    import claude_code_sessions
    from claude_code_sessions.registry import Host, save_host

    claude_code_sessions.register(ctx)
    save_host(home / "claude-code-sessions.yaml",
              Host(alias=HOST, search_roots=[str(home.parent / "none")], commands=["claude"]))
    out = json.loads(ctx.tools["claude_hosts"]({"action": "scan", "host": HOST}))
    return out


# --- plugin.yaml ------------------------------------------------------------------------------

def schema():
    from ruamel.yaml import YAML  # a Hermes core dependency
    text = (REPO / "claude_code_sessions" / "plugin.yaml").read_text(encoding="utf-8")
    return YAML(typ="safe", pure=True).load(text)["config_schema"]


def test_schema_declares_ssh_command_as_list_defaulting_to_ssh():
    """The shape Hermes shows the user for the setting."""
    entry = schema()["ssh_command"]
    assert entry["type"] == "list"
    assert entry["default"] == ["ssh"]


def test_schema_has_no_registry_path():
    assert "registry_path" not in schema(), "the registry is fixed at <HERMES_HOME>/claude-code-sessions.yaml"


def test_every_schema_key_is_read_by_the_code(home, ctxs):
    """Guard against drift: a setting Hermes shows must be one the plugin reads through get_config."""
    from claude_code_sessions.hermes_host import HermesHost
    ctx = ctxs()
    import claude_code_sessions
    claude_code_sessions.register(ctx)
    host = HermesHost(ctx)
    host.ssh_command()
    host.page_title()
    unread = set(schema()) - set(ctx.read)
    assert not unread, "plugin.yaml shows settings the code never reads: %s" % sorted(unread)


def test_every_setting_the_code_reads_is_declared_in_the_schema(home, ctxs, monkeypatch):
    """k29, the other direction: what the code reads through get_config is what Hermes shows.

    Drives the code paths that read settings with a recording ctx (register, the host's
    ssh_command, the watcher start `ensure`; the Watcher itself is a stub that ends at once) and
    compares the keys read with plugin.yaml's config_schema. A key read but not declared is a
    hidden switch: Hermes' settings page and `hermes plugins config` refuse it.
    """
    import claude_code_sessions
    from claude_code_sessions import watcher
    from claude_code_sessions.hermes_host import HermesHost
    from claude_code_sessions.remote import Remote

    class EndsAtOnce:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self):
            return None

    monkeypatch.setattr(watcher, "Watcher", EndsAtOnce)
    ctx = ctxs()
    claude_code_sessions.register(ctx)
    host = HermesHost(ctx)
    host.ssh_command()
    host.page_title()
    watcher.ensure(host, Remote(host=HOST)).result(10)
    undeclared = set(ctx.read) - set(schema())
    assert not undeclared, "the code reads settings that plugin.yaml does not declare: %s" % sorted(undeclared)


def test_every_get_config_call_in_the_package_names_its_key_literally():
    """Companion of the guard above: it sees only the keys the driven paths read. A call whose key is
    a literal in the source can be checked against the schema without driving it; one whose key is a
    variable cannot, so it is refused."""
    import ast
    undeclared, indirect = [], []
    for path in sorted((REPO / "claude_code_sessions").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "get_config":
                key = node.args[0] if node.args else None
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    if key.value not in schema():
                        undeclared.append("%s:%d %s" % (path.name, node.lineno, key.value))
                else:
                    indirect.append("%s:%d" % (path.name, node.lineno))
    assert not indirect, "get_config with a key that is not a string literal: %s" % indirect
    assert not undeclared, "get_config keys missing from config_schema: %s" % undeclared


# --- HermesHost.ssh_command -------------------------------------------------------------------

def test_ssh_command_defaults_to_ssh(home, ctxs):
    from claude_code_sessions.hermes_host import HermesHost
    assert HermesHost(ctxs()).ssh_command() == ("ssh",)


def test_ssh_command_reads_the_setting(home, ctxs):
    from claude_code_sessions.hermes_host import HermesHost
    words = ["C:/Windows/System32/OpenSSH/ssh.exe", "-F", "cfg"]
    assert HermesHost(ctxs({"ssh_command": words})).ssh_command() == tuple(words)


@pytest.mark.parametrize("bad", ["ssh -F cfg", [], [""], ["ssh", ""], ["ssh", 3], None, 7, {"a": "b"}])
def test_invalid_ssh_command_gives_default_and_a_warning(home, ctxs, caplog, bad):
    from claude_code_sessions.hermes_host import HermesHost
    host = HermesHost(ctxs({"ssh_command": bad}))
    with caplog.at_level(logging.WARNING, logger="claude_code_sessions"):
        assert host.ssh_command() == ("ssh",)
    warned = [r for r in caplog.records if r.levelno == logging.WARNING and "ssh_command" in r.getMessage()]
    assert len(warned) == 1, "expected one warning naming ssh_command, got %r" % caplog.messages


# --- through the registered tools ---------------------------------------------------------------

def test_registered_tools_run_the_configured_ssh_command(home, ctxs):
    ctx = ctxs({"ssh_command": [*FAKE_SSH_WORDS, "-F", "cfg-from-setting"]})
    out = scan_through_tools(ctx, home)
    assert out.get("status") == "ok", out
    calls = logged_calls(home)
    assert calls, "no ssh call reached the configured program"
    for argv in calls:  # every call, not only the first
        assert argv[:4] == ["-F", "cfg-from-setting", "-o", "BatchMode=yes"], argv


@ON_PATH
def test_registered_tools_default_to_plain_ssh(home, ctxs, tmp_path, monkeypatch):
    """Unset: the program is `ssh` from PATH; a stand-in named ssh there proves it is what ran."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").symlink_to(FAKE_SSH)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    out = scan_through_tools(ctxs(), home)
    assert out.get("status") == "ok", out
    calls = logged_calls(home)
    assert calls and all(argv[:2] == ["-o", "BatchMode=yes"] for argv in calls), calls


@ON_PATH
def test_registered_tools_with_invalid_setting_use_default_ssh(home, ctxs, tmp_path, monkeypatch, caplog):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").symlink_to(FAKE_SSH)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    with caplog.at_level(logging.WARNING, logger="claude_code_sessions"):
        out = scan_through_tools(ctxs({"ssh_command": "not a list"}), home)
    assert out.get("status") == "ok", out
    assert logged_calls(home), "the default ssh was not used"
    assert any("ssh_command" in m for m in caplog.messages)

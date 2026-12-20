"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME and HOME; driven by
test_command_contract.py. Writes one JSON object to the file named by argv[1]. Not a test module.

The plugin is loaded as Hermes loads it (discover_and_load). The command is then reached the way Hermes' own
surfaces reach it: the registry (`get_plugin_commands`), the name resolver messaging uses
(`registered_plugin_command`), `plugin_command_dispatch.invoke_plugin_command` with the context keywords every
surface passes, `plugins_dispatch.resolve_plugin_command_result`, and the Telegram menu builder
(`commands_platforms.telegram_bot_commands`). The registry of the home names hosts on tests/fake_ssh, with a fake
`claude` that prints a fixed `claude agents --json`. No real Claude Code session, nothing leaves this machine.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), "refusing to run against %s" % home

out: dict = {}


def check(name):
    def wrap(fn):
        try:
            out[name] = {"value": fn()}
        except BaseException as exc:  # noqa: BLE001 - every failure is a result here
            out[name] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        return fn
    return wrap


from hermes_cli.plugins import get_plugin_manager  # noqa: E402

manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out["loaded"] = loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None)


def run(typed, raw_args, **surface):
    """Resolve the typed spelling, call the handler with the keywords a surface passes (default: the messaging
    gateway's, gateway/run_inbound_hooks.py:403-407; `surface` overrides them, e.g. platform="cli" as cli.py:1327
    passes it, or drops `platform` with platform=None -> the key is left out), await."""
    from hermes_cli.plugin_command_dispatch import invoke_plugin_command
    from hermes_cli.plugins import get_plugin_command_handler, registered_plugin_command
    from hermes_cli.plugins_dispatch import resolve_plugin_command_result

    registered = registered_plugin_command(typed)
    assert registered, "no plugin command answers /%s" % typed
    handler = get_plugin_command_handler(registered)
    context = dict(source="gateway", session_id="20261220_101500_ab12cd", session_key="agent:main:local:dm:4f1c",
                   platform="telegram")
    context.update(surface)
    if context["platform"] is None:
        del context["platform"]
    result = invoke_plugin_command(handler, raw_args, **context)
    return {"registered": registered, "text": str(resolve_plugin_command_result(result))}


@check("registry")
def _registry():
    from hermes_cli.plugins import get_plugin_commands

    entry = get_plugin_commands().get("claude-sessions")
    assert entry is not None, sorted(get_plugin_commands())
    return {"plugin": entry["plugin"], "description": entry["description"], "args_hint": entry["args_hint"],
            "busy_policy": entry.get("busy_policy")}


@check("dispatch_all")
def _all():
    return run("claude-sessions", "")


@check("dispatch_telegram_spelling")
def _telegram():
    return run("claude_sessions", "box1")


@check("dispatch_one_host")
def _one():
    return run("claude-sessions", "box2")


@check("dispatch_unknown_host")
def _unknown():
    return run("claude-sessions", "nope")


@check("dispatch_cli")
def _cli():
    return run("claude-sessions", "", source=None, platform="cli")          # cli.py:1327-1331


@check("dispatch_tui")
def _tui():
    return run("claude-sessions", "", source=None, platform="tui")          # tui_gateway/methods_tools_plugin_commands.py:29


@check("dispatch_desktop")
def _desktop():
    return run("claude-sessions", "", source=None, platform="desktop")


@check("dispatch_slack")
def _slack():
    return run("claude-sessions", "", platform="slack")


@check("dispatch_discord")
def _discord():
    return run("claude-sessions", "", platform="discord")


@check("dispatch_no_platform")
def _no_platform():
    return run("claude-sessions", "", platform=None)


@check("dispatch_unknown_host_cli")
def _unknown_cli():
    return run("claude-sessions", "nope", source=None, platform="cli")


@check("image_patterns")
def _patterns():
    from gateway.platforms.base import HTML_IMAGE_TAG_PATTERN, MD_IMAGE_TAG_PATTERN

    return [MD_IMAGE_TAG_PATTERN, HTML_IMAGE_TAG_PATTERN]


@check("telegram_menu")
def _menu():
    from hermes_cli.commands_platforms import telegram_bot_commands

    return [[n, d] for n, d in telegram_bot_commands()]


Path(sys.argv[1]).write_text(json.dumps(out), encoding="utf-8")

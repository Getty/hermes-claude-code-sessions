"""Claude Code sessions in Hermes: the plugin entry point.

Hermes imports this package and calls ``register(ctx)`` once per profile. Import stays cheap:
nothing beyond the standard library is imported until ``register`` runs.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def register(ctx) -> None:
    _register_skill(ctx)
    deps = _register_tools(ctx)
    _register_command(ctx, deps)


def _register_tools(ctx):
    """The tools claude_hosts, claude_sessions, claude_inbox in the toolset claude_code_sessions.

    The HermesHost takes the profile's home while ``register`` runs with it bound
    (docs/hermes-interfaces.md 1); the registry file lives there. The handlers are synchronous and
    return JSON text.
    """
    from . import confirm_gate, tools
    from .hermes_host import HermesHost

    hermes = HermesHost(ctx)
    deps = tools.Deps(hermes=hermes, registry_path=hermes.registry_path, remote=tools.remote_factory(hermes))
    # k50: a confirming call is put to the user in Hermes' approval dialog (docs/hermes-interfaces.md 8c)
    ctx.register_hook("pre_tool_call", confirm_gate.pre_tool_call)
    for name, schema in tools.SCHEMAS.items():
        ctx.register_tool(name, tools.TOOLSET, schema, _handler(getattr(tools, name), deps),
                          is_async=False, description=schema["description"])
    return deps


def _register_command(ctx, deps) -> None:
    """The slash command /claude-sessions [host] (docs/hermes-interfaces.md 8f.5).

    Hermes passes raw_args and, to a handler with **kwargs, every context keyword; this one needs
    ``platform``, the surface that decides the form of the answer (k114, 8f.5a). The handler is
    synchronous: the gateway runs it in an executor, the hosts are asked on threads.
    """
    from . import command

    def handle(raw_args, **context):
        return command.claude_sessions(raw_args, deps, platform=context.get("platform"))

    ctx.register_command(command.NAME, handle, description=command.DESCRIPTION, args_hint=command.ARGS_HINT)


def _handler(entry, deps):
    def handle(args, **context):
        # Hermes names the conversation to handler and pre_tool_call hook alike (tools/calls.py, 8c)
        return entry(args, deps, session_id=context.get("session_id") or "")

    return handle


def _register_skill(ctx) -> None:
    """The bundled Hermes skill, served as ``claude-code-sessions:claude-code-sessions``: Hermes puts the
    plugin's manifest name before it (k129; pinned Hermes ``hermes_cli/plugins_content.py:53-54``).

    A native plugin's skills/ folder is not discovered by itself at the pinned Hermes; only
    ``ctx.register_skill`` lists it. A broken or missing SKILL.md is logged and costs the plugin
    nothing else.
    """
    from pathlib import Path

    try:
        from ruamel.yaml import YAML  # a Hermes core dependency

        skill_md = Path(__file__).parent / "skills" / "claude-code-sessions" / "SKILL.md"
        frontmatter = YAML(typ="safe", pure=True).load(skill_md.read_text(encoding="utf-8").split("---", 2)[1])
        ctx.register_skill("claude-code-sessions", skill_md, frontmatter["description"], frontmatter)
    except Exception:
        log.warning("claude_code_sessions: the bundled skill was not registered", exc_info=True)

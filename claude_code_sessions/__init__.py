"""Claude Code sessions in Hermes: the plugin entry point.

Hermes imports this package and calls ``register(ctx)`` once per profile. Import stays cheap:
nothing beyond the standard library is imported until ``register`` runs.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def register(ctx) -> None:
    _register_skill(ctx)
    _register_tools(ctx)


def _register_tools(ctx) -> None:
    """The tools claude_hosts, claude_sessions, claude_inbox in the toolset claude_code_sessions.

    The HermesHost takes the profile's home while ``register`` runs with it bound
    (docs/hermes-interfaces.md 1); the registry file lives there. The handlers are synchronous and
    return JSON text.
    """
    from . import tools
    from .hermes_host import HermesHost
    from .remote import Remote

    hermes = HermesHost(ctx)
    # The setting is read per Remote: Hermes saves a changed setting without reloading the plugin.
    deps = tools.Deps(hermes=hermes, registry_path=hermes.registry_path,
                      remote=lambda alias: Remote(host=alias, ssh=hermes.ssh_command()))
    for name, schema in tools.SCHEMAS.items():
        ctx.register_tool(name, tools.TOOLSET, schema, _handler(getattr(tools, name), deps),
                          is_async=False, description=schema["description"])


def _handler(entry, deps):
    def handle(args, **_context):
        return entry(args, deps)

    return handle


def _register_skill(ctx) -> None:
    """The bundled Hermes skill, served as ``claude_code_sessions:claude-code-sessions``.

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

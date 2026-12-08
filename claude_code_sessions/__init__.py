"""Claude Code sessions in Hermes: the plugin entry point.

Hermes imports this package and calls ``register(ctx)`` once per profile. Import stays cheap:
nothing beyond the standard library is imported until ``register`` runs.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def register(ctx) -> None:
    _register_skill(ctx)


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

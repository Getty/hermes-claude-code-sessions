"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by
test_registration.py. Writes one JSON object to the file named by argv[1]. Not a test module."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), f"refusing to run against {home}"

from hermes_cli.plugins import get_plugin_manager  # noqa: E402

manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get("claude_code_sessions")
skill_md = manager.find_plugin_skill("claude_code_sessions:claude-code-sessions")
out = {
    "plugin": {"found": loaded is not None, "enabled": getattr(loaded, "enabled", None),
               "error": str(getattr(loaded, "error", None) or "") or None},
    "skills": manager.list_plugin_skills("claude_code_sessions"),
    "skill_path": str(skill_md) if skill_md else None,
}
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

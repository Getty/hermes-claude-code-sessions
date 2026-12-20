"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by
test_windows_host_guide_served.py. Writes one JSON object to the file named by argv[1]. Not a test module."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), f"refusing to run against {home}"

from hermes_cli.plugins import get_plugin_manager  # noqa: E402
from tools.skills_tool import skill_view  # noqa: E402

get_plugin_manager().discover_and_load()
name = PLUGIN_ID + ":claude-code-sessions"
out = {
    "plain": json.loads(skill_view(name)),
    "guide": json.loads(skill_view(name, file_path="references/windows-host.md")),
}
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

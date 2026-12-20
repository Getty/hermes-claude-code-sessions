"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by
test_state_takeover.py. Loads the plugin through Hermes' plugin manager (which calls the plugin's
register) and writes one JSON object to the file named by argv[1]: whether it loaded, and the names
Hermes gives the plugin-data directories of the old and the new id. Not a test module."""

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
from hermes_cli.plugins_state import PluginState  # noqa: E402

manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out = {
    "loaded": loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None),
    "error": str(getattr(loaded, "error", None) or "") or None,
    "old_dir": PluginState("claude_code_sessions").data_dir.name,
    "new_dir": PluginState(PLUGIN_ID).data_dir.name,
}
Path(sys.argv[1]).write_text(json.dumps(out), encoding="utf-8")

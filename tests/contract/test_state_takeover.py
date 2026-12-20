"""The plugin takes its state over from the old id on load (card k129, part 1 of k128).

Hermes keeps a plugin's durable state in `<HERMES_HOME>/plugin-data/agent-plugin-<slug>-<sha256(id)[:8]>/
state.json` (`hermes_cli/plugins_state.py:93-101`, `plugins_manifest.py:60-64`, pinned Hermes v1.0.7). The
rename from `claude_code_sessions` to `claude-code-sessions` therefore changes the directory. The one
automatic part of the move (the config moves by the handbook step):

- the new directory has no `state.json`, the old one has: the old file is copied into the new directory,
  byte for byte; the old file and its directory stay as they were (copy, never move or delete);
- a `state.json` already in the new directory is never overwritten;
- no old directory: nothing happens, the plugin loads without an error and creates no old directory.

A subprocess (state_takeover_probe.py) runs the pinned Hermes against a throwaway home under
.dev/test-homes/ and loads the plugin through Hermes' plugin manager. The directory names are computed here
from the digest rule and checked against what Hermes itself names (the probe reports them). Not exercised on
Windows.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from fakes import PLUGIN_ID, PLUGINS_ENABLED, hermes_cwd, hermes_missing_reason, hermes_python, link_package

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = hermes_python()
PROBE = Path(__file__).with_name("state_takeover_probe.py")

OLD_BYTES = b'{"sessions": {"box1": {"3f9a1c20": {"entry": "alpha"}}}, "note": "from the old id"}\n'
NEW_BYTES = b'{"already": "the new one"}\n'


def data_dir_name(plugin_id):
    return "agent-plugin-%s-%s" % (plugin_id, hashlib.sha256(plugin_id.encode("utf-8")).hexdigest()[:8])


OLD_DIR = data_dir_name("claude_code_sessions")
NEW_DIR = data_dir_name("claude-code-sessions")


@contextlib.contextmanager
def loaded_home(old=None, new=None):
    """Load the plugin in a throwaway home with the given `state.json` bytes in the old / new data
    directory (None: no such directory) and yield (probe output, the home)."""
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="takeover-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / PLUGIN_ID, PACKAGE)
        (home / "config.yaml").write_text(PLUGINS_ENABLED, encoding="utf-8")
        for name, content in ((OLD_DIR, old), (NEW_DIR, new)):
            if content is not None:
                (home / "plugin-data" / name).mkdir(parents=True)
                (home / "plugin-data" / name / "state.json").write_bytes(content)
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home)}
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=hermes_cwd(),
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, run.stderr[-2000:]
        yield json.loads(result_file.read_text(encoding="utf-8")), home
    finally:
        shutil.rmtree(home, ignore_errors=True)


def state(home, name):
    return home / "plugin-data" / name / "state.json"


def test_the_directory_names_computed_here_are_the_ones_hermes_uses():
    with loaded_home() as (out, home):
        assert (out["old_dir"], out["new_dir"]) == (OLD_DIR, NEW_DIR)


def test_the_old_state_is_copied_to_the_new_directory_and_left_where_it_was():
    with loaded_home(old=OLD_BYTES) as (out, home):
        assert out["loaded"], out
        assert state(home, NEW_DIR).read_bytes() == OLD_BYTES, "the new data directory did not get the old state"
        assert state(home, OLD_DIR).read_bytes() == OLD_BYTES, "the old state.json was changed or removed"


def test_a_present_new_state_is_never_overwritten():
    with loaded_home(old=OLD_BYTES, new=NEW_BYTES) as (out, home):
        assert out["loaded"], out
        assert state(home, NEW_DIR).read_bytes() == NEW_BYTES
        assert state(home, OLD_DIR).read_bytes() == OLD_BYTES


def test_without_an_old_directory_nothing_happens_and_nothing_fails():
    with loaded_home() as (out, home):
        assert out["loaded"], out
        assert not (home / "plugin-data" / OLD_DIR).exists(), "the plugin made an old data directory"
        assert not state(home, NEW_DIR).exists(), "a state.json appeared out of nothing"

"""Hermes at the pin loads the package and registers its skill.

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway
HERMES_HOME under .dev/test-homes/ whose config.yaml enables the package and whose plugins/ folder
links to the package in this repository (what `make dev-link` does for .dev/home). The maintainer's
own Hermes home is never touched."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = DEV / "venv" / "bin" / "python"
PROBE = Path(__file__).with_name("hermes_registration_probe.py")
SKILL = "claude_code_sessions:claude-code-sessions"


@pytest.fixture
def throwaway_home():
    if not VENV_PYTHON.exists():
        pytest.fail(f"pinned Hermes venv missing: run `make dev-env` ({VENV_PYTHON})")
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="registration-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        (home / "plugins" / "claude_code_sessions").symlink_to(PACKAGE)
        (home / "config.yaml").write_text('plugins:\n  enabled: ["claude_code_sessions"]\n', encoding="utf-8")
        yield home
    finally:
        shutil.rmtree(home, ignore_errors=True)


def test_plugin_loads_and_registers_skill(throwaway_home):
    result_file = throwaway_home / "result.json"
    env = {**os.environ, "HERMES_HOME": str(throwaway_home)}
    run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=DEV / "hermes-agent",
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(result_file.read_text(encoding="utf-8"))

    assert out["plugin"]["found"], f"Hermes did not discover the package: {out}"
    assert out["plugin"]["enabled"], f"package discovered but not enabled/loaded: {out}"
    assert out["plugin"]["error"] is None, out["plugin"]["error"]
    assert out["skills"] == ["claude-code-sessions"], f"skill not registered as {SKILL}: {out}"
    assert out["skill_path"] and Path(out["skill_path"]).is_file()

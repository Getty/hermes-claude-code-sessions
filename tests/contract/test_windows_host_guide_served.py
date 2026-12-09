"""The Windows-host guide is served through the pinned Hermes (card k78).

Same setup as test_registration.py: a throwaway HERMES_HOME under .dev/test-homes/ that enables the
package; the maintainer's own Hermes home is never touched. The probe asks Hermes' own
`skill_view` for the guide file of the plugin skill."""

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
PROBE = Path(__file__).with_name("hermes_skill_view_probe.py")
GUIDE = "references/windows-host.md"


@pytest.fixture(scope="module")
def views():
    if not VENV_PYTHON.exists():
        pytest.fail(f"pinned Hermes venv missing: run `make dev-env` ({VENV_PYTHON})")
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="skill-view-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        (home / "plugins" / "claude_code_sessions").symlink_to(PACKAGE)
        (home / "config.yaml").write_text('plugins:\n  enabled: ["claude_code_sessions"]\n', encoding="utf-8")
        result_file = home / "result.json"
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)],
                             env={**os.environ, "HERMES_HOME": str(home)}, cwd=DEV / "hermes-agent",
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, run.stderr[-2000:]
        return json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


def test_hermes_serves_the_windows_host_guide_through_skill_view(views):
    guide = views["guide"]
    assert guide.get("success") is True, f"skill_view did not serve {GUIDE}: {guide}"
    assert "OpenSSH" in guide.get("content", ""), "the served file has no guide content"


def test_skill_view_lists_the_guide_as_a_linked_file(views):
    linked = (views["plain"].get("linked_files") or {}).get("references", [])
    assert GUIDE in linked, f"linked_files of the skill do not list {GUIDE}: {linked}"

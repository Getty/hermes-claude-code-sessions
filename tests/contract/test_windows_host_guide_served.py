"""The Windows-host guide is served through the pinned Hermes (card k78).

Same setup as test_registration.py: a throwaway HERMES_HOME under .dev/test-homes/ that enables the
package; the maintainer's own Hermes home is never touched. The probe asks Hermes' own
`skill_view` for the guide file of the plugin skill."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from fakes import hermes_cwd, hermes_missing_reason, hermes_python, link_package, PLUGIN_ID, PLUGINS_ENABLED, new_test_home

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = hermes_python()
PROBE = Path(__file__).with_name("hermes_skill_view_probe.py")
GUIDE = "references/windows-host.md"


@pytest.fixture(scope="module")
def views():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    home = new_test_home(DEV, "skill-view-")
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / PLUGIN_ID, PACKAGE)
        (home / "config.yaml").write_text(PLUGINS_ENABLED, encoding="utf-8")
        result_file = home / "result.json"
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)],
                             env={**os.environ, "HERMES_HOME": str(home)}, cwd=hermes_cwd(),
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
    # Hermes on Windows lists them with its own separator, `references\\windows-host.md` (k127)
    linked = [p.replace("\\", "/") for p in (views["plain"].get("linked_files") or {}).get("references", [])]
    assert GUIDE in linked, f"linked_files of the skill do not list {GUIDE}: {linked}"

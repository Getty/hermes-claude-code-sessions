"""Hermes' install-time plugin scan at the pin rates the package safe (k40, S7).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway
HERMES_HOME under .dev/test-homes/ and calls `hermes_cli.plugins_install_scan.scan_plugin`, the scan
`hermes plugins install` applies, on the package folder (scan_probe.py). The maintainer's own Hermes
home is never touched. A high finding makes the verdict `caution`, which asks the user to confirm
the install; `dangerous` blocks it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from fakes import hermes_cwd, hermes_missing_reason, hermes_python

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = hermes_python()
PROBE = Path(__file__).with_name("scan_probe.py")


@pytest.fixture(scope="module")
def scan():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="scan-", dir=DEV / "test-homes"))
    try:
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home)}
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(PACKAGE), str(result_file)], env=env,
                             cwd=hermes_cwd(), capture_output=True, text=True, timeout=180)
        assert run.returncode == 0, run.stderr[-3000:]
        yield json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


def test_scan_has_no_high_or_critical_finding(scan):
    bad = [f for f in scan["findings"] if f["severity"] in ("high", "critical")]
    assert bad == [], "the install scan flags: " + "; ".join(
        "%s %s:%s %r" % (f["pattern_id"], f["file"], f["line"], f["match"]) for f in bad)


def test_scan_verdict_is_safe_so_install_needs_no_confirmation(scan):
    assert scan["verdict"] not in ("caution", "dangerous"), (scan["verdict"], scan["findings"])
    assert scan["allowed"] is True, scan["reason"]

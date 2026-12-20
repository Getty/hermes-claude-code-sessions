"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by
test_install_scan.py. Runs the plugin scan Hermes applies on `hermes plugins install`/`update`
(hermes_cli.plugins_install_scan.scan_plugin) on the folder argv[1] and writes one JSON object to the
file argv[2]. Not a test module."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), f"refusing to run against {home}"

from hermes_cli.plugins_install_scan import scan_plugin, should_allow_plugin_install  # noqa: E402

result = scan_plugin(Path(sys.argv[1]), source="local")
allowed, reason = should_allow_plugin_install(result)
out = {
    "verdict": result.verdict,
    "scanner_version": result.scan_provenance.get("scanner_version"),
    "allowed": allowed,
    "reason": reason,
    "findings": [{"pattern_id": f.pattern_id, "severity": f.severity, "file": f.file, "line": f.line,
                  "match": f.match} for f in result.findings],
}
Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

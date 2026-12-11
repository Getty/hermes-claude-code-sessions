"""The confirmation gate through a real `hermes serve` (card k50; docs/hermes-interfaces.md 8c, last section).

confirm_gate_serve_probe.py starts the pinned Hermes backend the way Desktop does, with the plugin enabled in a
throwaway home under .dev/test-homes/, a scripted loopback model and Desktop-shaped WebSocket clients, using
Hermes' own test harness (tests/fakes/fake_llm_provider.py, tests/e2e/core/terminal/_gateway_client.py in
.dev/hermes-agent). The scripted model does what the real one did in k31: previews, then confirms in its very
next request. The client sees (and answers) the server's `approval` request, as the Desktop renderer does.
The backend and the model server are stopped at the end. No credential, no ssh, no Claude Code session; the
maintainer's own Hermes home is never touched.

Not exercised: the Desktop renderer itself, Telegram, Windows, `approvals.mode: off` (the in-process contract
test covers it).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = DEV / "venv" / "bin" / "python"
HERMES = DEV / "hermes-agent"
PROBE = Path(__file__).with_name("confirm_gate_serve_probe.py")

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the backend's process group is POSIX")


@pytest.fixture(scope="module")
def serve():
    if not VENV_PYTHON.exists():
        pytest.fail(f"pinned Hermes venv missing: run `make dev-env` ({VENV_PYTHON})")
    if not (HERMES / "tests" / "fakes" / "fake_llm_provider.py").exists():
        pytest.fail("the pinned Hermes lacks tests/fakes/fake_llm_provider.py: the pin moved?")
    (DEV / "test-homes").mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="serve-", dir=DEV / "test-homes"))
    try:
        result_file = root / "result.json"
        env = {k: v for k, v in os.environ.items()
               if k not in ("HERMES_HOME", "HERMES_YOLO_MODE", "HERMES_GATEWAY_SESSION", "HERMES_EXEC_ASK")}
        env["PYTHONPATH"] = str(HERMES)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file), str(root), str(PACKAGE)], env=env,
                             cwd=HERMES, capture_output=True, text=True, timeout=420)
        assert run.returncode == 0, (run.stdout[-1500:] + run.stderr[-3000:])
        yield json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def case(out, name):
    assert name in out, f"probe did not reach {name!r}: {sorted(out)}"
    step = out[name]
    assert "error" not in step, f"{name}: {step['error']}\n{step.get('trace', '')}\n{out.get('logs', '')}"
    return step["value"]


def saved(result, name):
    return f"\n  {name}:\n" in result["file"]


def test_a_same_turn_confirm_reaches_the_user_as_an_approval_request(serve):
    res = case(serve, "approve")
    assert len(res["approvals"]) == 1, "the confirming call must open exactly one approval request"
    [request] = res["approvals"]
    assert "sa" in request["description"] and "box1" in request["description"], request
    assert "claude_hosts" in request["command"], request
    assert len(res["tool_results"]) == 2
    assert saved(res, "sa"), "the approved call did not run"
    assert '"saved": ["sa"]' in res["tool_results"][1], res["tool_results"][1]


def test_deny_in_the_dialog_blocks_the_tool(serve):
    res = case(serve, "deny")
    assert len(res["approvals"]) == 1
    assert not saved(res, "sd"), "the denied call ran"
    assert "BLOCKED" in res["tool_results"][1], res["tool_results"][1]


def test_confirm_without_a_preview_never_reaches_the_user(serve):
    res = case(serve, "nopreview")
    assert res["approvals"] == [], "an unpreviewed confirm opened a dialog"
    assert not saved(res, "sn")
    assert "confirm" in res["tool_results"][0], res["tool_results"][0]


def test_always_in_the_dialog_does_not_approve_the_next_confirm(serve):
    res = case(serve, "always")
    assert len(res["approvals"]) == 2, "the second preview+confirm must ask again after an 'always'"
    assert saved(res, "sx") and saved(res, "sy")
    assert len(serve["allowlist"]) == 1 and serve["allowlist"][0].startswith("plugin_rule:claude_code_sessions")

"""The confirmation gate at the pinned Hermes (card k50; docs/hermes-interfaces.md 8c).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway
HERMES_HOME under .dev/test-homes/ whose config.yaml enables the package, with the package linked
into its plugins/ folder. confirm_gate_probe.py loads the plugin as Hermes loads it and sends model
tool calls through `tools.calls.handle_function_call`: Hermes' own `pre_tool_call` dispatch, its
approval gate (`request_tool_approval`) and then the handler. The dialog is answered by the callback
the CLI uses (`set_approval_callback`, HERMES_INTERACTIVE=1), which records what the user is shown.
The action is `claude_hosts accept_entries`: it writes only the registry file in the throwaway home.
No ssh, no Claude Code session, no model; the maintainer's own Hermes home is never touched.

Not exercised: Hermes Desktop, the gateway approval surface, Telegram, Windows. The scripted
`hermes serve` path is test_confirm_gate_serve.py.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from fakes import hermes_cwd, hermes_missing_reason, hermes_python, link_package

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = hermes_python()
PROBE = Path(__file__).with_name("confirm_gate_probe.py")


def run_probe(mode: str) -> dict:
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix=f"gate-{mode}-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / "claude_code_sessions", PACKAGE)
        (home / "config.yaml").write_text(
            'plugins:\n  enabled: ["claude_code_sessions"]\napprovals:\n  mode: %s\n  timeout: 20\n' % mode,
            encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home)}
        for var in ("HERMES_YOLO_MODE", "HERMES_GATEWAY_SESSION", "HERMES_EXEC_ASK", "HERMES_SESSION_KEY"):
            env.pop(var, None)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file), mode], env=env,
                             cwd=hermes_cwd(), capture_output=True, text=True, timeout=240)
        assert run.returncode == 0, run.stderr[-3000:]
        return json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.fixture(scope="module")
def manual():
    return run_probe("manual")


@pytest.fixture(scope="module")
def off():
    return run_probe("off")


def value(out, name):
    assert out.get("loaded"), "Hermes did not load the package"
    assert name in out, f"probe did not reach {name!r} (an earlier step failed): {sorted(out)}"
    step = out[name]
    assert "error" not in step, f"{name}: {step['error']}\n{step.get('trace', '')}"
    return step["value"]


def saved(result, name):
    """Is the entry in the registry file the call left?"""
    return f"\n  {name}:\n" in result["file"]


def status(result):
    try:
        data = json.loads(result["raw"])
    except ValueError:
        return None
    return data.get("status") if isinstance(data, dict) else None


def test_the_plugin_registers_a_pre_tool_call_hook(manual):
    assert manual["loaded"]
    assert manual["hook_registered"], "no pre_tool_call hook is registered after the plugin loaded"


def test_the_first_call_only_describes_and_asks_nobody(manual):
    first = value(manual, "preview")
    assert status(first) == "confirm_needed", first["raw"]
    assert first["asked"] == [], "the unconfirmed call opened a dialog"
    assert not saved(first, "delta")


def test_confirm_without_a_preview_is_blocked_without_asking(manual):
    res = value(manual, "no_preview")
    assert res["asked"] == [], "Hermes asked the user for a call nobody had previewed"
    assert not saved(res, "ghost"), "an unpreviewed confirm wrote the entry"
    assert status(res) != "ok", res["raw"]
    assert "confirm" in res["raw"], f"the block does not tell the model to call without confirm first: {res['raw']}"


def test_approve_once_shows_the_preview_and_runs_the_tool(manual):
    preview, res = value(manual, "preview"), value(manual, "approve_once")
    assert len(res["asked"]) == 1, "Hermes must ask exactly once"
    [dialog] = res["asked"]
    shown = json.loads(preview["raw"])["description"]
    assert dialog["description"] == shown, "the dialog is not the description of the preview"
    assert "delta" in dialog["description"] and "/srv/dev/delta" in dialog["description"], (
        "the dialog does not say which entry is approved")
    assert "claude_hosts" in dialog["command"]
    assert status(res) == "ok", res["raw"]
    assert saved(res, "delta"), "the approved call did not run"


def test_the_preview_serves_one_approval(manual):
    res = value(manual, "second_confirm")
    assert res["asked"] == [] and status(res) != "ok", res["raw"]


def test_deny_blocks_and_does_nothing_and_a_retry_is_not_asked_again(manual):
    step = value(manual, "deny")
    denied, retry = step["denied"], step["retry"]
    assert len(denied["asked"]) == 1
    assert "BLOCKED" in denied["raw"] and status(denied) != "ok", denied["raw"]
    assert not saved(denied, "epsilon"), "a denied call ran anyway"
    assert retry["asked"] == [], "a retry after deny reached the user without a new preview"
    assert not saved(retry, "epsilon")


def test_a_preview_of_another_conversation_is_not_approved(manual):
    res = value(manual, "other_session")
    assert res["asked"] == [] and not saved(res, "zeta"), res["raw"]


def test_changed_arguments_are_blocked(manual):
    res = value(manual, "changed_args")
    assert res["asked"] == [] and not saved(res, "eta") and not saved(res, "iota"), res["raw"]


def test_always_never_approves_a_later_call(manual):
    step = value(manual, "always")
    assert len(step["first"]["asked"]) == 1 and saved(step["first"], "theta")
    new = [k for k in step["after_first"] if k not in step["before"]]
    assert len(new) == 1 and new[0].startswith("plugin_rule:claude_code_sessions"), new
    assert "call_0" in new[0], "the rule key does not carry the tool_call_id"
    # same tool_call_id ("call_0") again, a new preview: Hermes must ask again
    second = step["second"]
    assert len(second["asked"]) == 1, "an earlier 'always' approved a later call without asking"
    assert saved(second, "kappa") and status(second) == "ok", second["raw"]
    assert new[0] in step["after_second"]
    assert len(set(step["after_second"]) - set(step["before"])) == 1, "the 'once' answer must persist nothing"


def test_the_hook_reads_the_arguments_before_hermes_repairs_them(manual):
    out = value(manual, "string_confirm_and_json_entries")
    assert out["action"] == "approve", "confirm 'true' and entries as JSON text must still find the preview"
    assert out["rule_key"].startswith("claude_code_sessions") and "call_s" in out["rule_key"]


def test_a_confirmed_call_that_skipped_the_hook_does_nothing(manual):
    res = value(manual, "without_hook")
    assert res["asked"] == 0
    assert not saved(res, "mu"), "the handler wrote an entry for a call no hook approved"
    assert "confirm_needed" in res["raw"], res["raw"]


def test_a_string_confirm_goes_through_the_dialog(manual):
    res = value(manual, "string_confirm")
    assert len(res["asked"]) == 1 and saved(res, "nu") and status(res) == "ok", res["raw"]


def test_nothing_else_reached_the_allowlist(manual):
    assert all(k.startswith("plugin_rule:claude_code_sessions") for k in manual["allowlist"]), manual["allowlist"]
    assert len(manual["allowlist"]) == 1, "only the one 'always' may persist"


# --- approvals off (the Desktop switch): Hermes' gate approves without asking -------------------


def test_approvals_off_runs_a_previewed_call_without_a_dialog(off):
    res = value(off, "approve_once")
    assert res["asked"] == [], "approvals are off: no dialog"
    assert status(res) == "ok" and saved(res, "delta"), res["raw"]


def test_approvals_off_still_needs_the_preview(off):
    res = value(off, "no_preview")
    assert not saved(res, "ghost") and status(res) != "ok", res["raw"]

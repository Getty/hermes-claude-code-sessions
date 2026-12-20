"""The three tools at the pinned Hermes (task 13, card k14; ruling T6).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway
HERMES_HOME under .dev/test-homes/ whose config.yaml enables the package and whose plugins/ folder
links to the package in this repository. tools_probe.py loads the plugin as Hermes does, reads the
tools from Hermes' registry and the model-facing definitions, and calls each tool's `list` action
through `handle_function_call`, the entry the agent loop uses. No registry file exists at first,
so no host is known and nothing reaches a machine. The maintainer's own Hermes home is never
touched.

Decisions of the test writer: the registry file is `<HERMES_HOME>/claude-code-sessions.yaml` (T2),
read by `claude_hosts list` without creating it; the handlers are synchronous (T1); the
conversation's key comes from `HermesHost.current_session_key()`, which reads Hermes'
`bound_session_key()` (T2).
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
PROBE = Path(__file__).with_name("tools_probe.py")
TOOLSET = "claude_code_sessions"
KEY = "agent:main:local:dm:4f1c"
ACTIONS = {
    "claude_hosts": {"list", "add", "scan", "accept_entries"},
    "claude_sessions": {"list", "start", "send", "result", "stop", "remove", "open", "follow", "unfollow"},
    "claude_inbox": {"list", "permissions", "answer"},
}


@pytest.fixture(scope="module")
def probe():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="tools-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / "claude_code_sessions", PACKAGE)
        (home / "config.yaml").write_text('plugins:\n  enabled: ["claude_code_sessions"]\n', encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home)}
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=hermes_cwd(),
                             capture_output=True, text=True, timeout=180)
        assert run.returncode == 0, run.stderr[-3000:]
        yield json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


def value(out, name):
    assert out.get("loaded"), "Hermes did not load the package"
    assert name in out, f"probe did not reach {name!r} (an earlier step failed): {sorted(out)}"
    step = out[name]
    assert "error" not in step, f"{name}: {step['error']}\n{step.get('trace', '')}"
    return step["value"]


def payload(result):
    assert result["type"] == "str", f"handler result reached Hermes as {result['type']}: {result['raw']}"
    data = json.loads(result["raw"])
    assert isinstance(data, dict), data
    return data


def test_tools_registered_in_toolset(probe):
    entries = value(probe, "entries")
    for name, actions in ACTIONS.items():
        entry = entries[name]
        assert entry is not None, f"{name} is not in Hermes' tool registry"
        assert entry["toolset"] == TOOLSET, f"{name} is in toolset {entry['toolset']!r}"
        assert entry["is_async"] is False
        assert entry["description"], f"{name} has no model-facing description"
        assert "action" in entry["required"]
        assert set(entry["actions"]) == actions, name
    assert set(value(probe, "toolset_tools")) == set(ACTIONS)


def test_manifest_provides_tools_equals_the_registered_tools(probe):
    """k41: plugin.yaml declares `provides_tools` (the field Hermes' plugin list and toolset opt-in
    read) as exactly the tools `register()` registers in the toolset at the pin."""
    from ruamel.yaml import YAML

    manifest = YAML(typ="safe").load((PACKAGE / "plugin.yaml").read_text(encoding="utf-8"))
    declared = manifest.get("provides_tools")
    assert isinstance(declared, list), "plugin.yaml has no provides_tools list"
    assert len(declared) == len(set(declared))
    assert set(declared) == set(value(probe, "toolset_tools"))
    assert set(declared) == {"claude_hosts", "claude_sessions", "claude_inbox"}


def test_toolset_resolves_to_the_tools(probe):
    """The enabled toolset yields exactly the three tool definitions (the raw catalog; with its
    default `tools.tool_search.enabled: auto` Hermes serves plugin tools behind tool_search)."""
    assert value(probe, "definitions") == sorted(ACTIONS)


def test_list_actions_return_json_through_hermes(probe):
    calls = value(probe, "list_calls")
    for name in ACTIONS:
        data = payload(calls[name])
        assert data.get("status") == "ok", f"{name} list: {data}"
    assert payload(calls["claude_hosts"])["hosts"] == []
    assert payload(calls["claude_inbox"])["events"] == []


def test_list_creates_no_registry_file(probe):
    listed = payload(value(probe, "list_calls")["claude_hosts"])
    assert listed.get("status") == "ok", f"claude_hosts list did not run: {listed}"
    assert value(probe, "file_after_lists") is False


def test_registry_file_lives_in_hermes_home(probe):
    data = payload(value(probe, "hosts_from_home"))
    assert data["status"] == "ok", data
    assert [h["alias"] for h in data["hosts"]] == ["box1"]
    assert [e["name"] for e in data["entries"]] == ["alpha"]


def test_session_key_read_from_bound_context(probe):
    assert value(probe, "session_key") == {"unbound": "", "bound": KEY}

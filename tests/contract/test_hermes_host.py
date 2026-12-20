"""HermesHost against the pinned Hermes (task 12, rulings R1 and R6).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway
HERMES_HOME under .dev/test-homes/ whose config.yaml enables the package, links it into plugins/
and sets one plugin setting (ssh_command). hermes_host_probe.py loads the plugin as Hermes does,
builds HermesHost on a real PluginContext for the loaded manifest and calls every ctx method
HermesHost uses: get_config, state, register_auxiliary_task, llm.complete, inject_message,
on_unload; then unloads the plugin through `PluginManager.unload`, the path Hermes takes on
disable and reload. The maintainer's own Hermes home is never touched.

What is real and what stands in: config, state, the auxiliary task registry, the LLM trust and
task gate, the ctx methods' signatures and the unload ledger are Hermes' own. No gateway runs,
so `inject_plugin_message` is replaced by a recorder for the wake/notify checks (the unpatched
call is checked too: without allow_gateway_injection Hermes refuses, and wake must say False);
the LLM provider is a canned `sync_caller` of Hermes' own PluginLlm.

Fix round 1 (review W1): a HermesHost built under a profile's home override (as `register` runs
for a profile that is not the process' home) keeps that profile for its background work: a
spawned coroutine and its to_thread call write ctx.state into the profile's file, not into
HERMES_HOME's. The spawn happens after the override was reset, so the host must carry the
context of its construction (ruling task-12-fix1.md), not the spawner's.

Card k14, ruling T12 (task-13-rulings.md; the test shape is mine): k14 builds the HermesHost in
`register`, which Hermes runs on a load worker thread marked by `_IN_PLUGIN_LOAD`
(hermes_cli/plugins_loader.py, `run_with_load_deadline`, at the pin). That marker must not travel
into the host's background work: there `in_plugin_load_worker()` is False, on the plugin loop and
in a to_thread call, while the W1 property (the profile's home) still holds.

Decisions of the test writer: the auxiliary task is registered by the time `HermesHost(ctx)`
returns; `ask_model` routes through it (`task=<that key>`), which Hermes' gate accepts only for a
task this plugin registered.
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
PROBE = Path(__file__).with_name("hermes_host_probe.py")
KEY = "agent:main:local:dm:4f1c"

CONFIG = """\
plugins:
  enabled: ["claude_code_sessions"]
  entries:
    claude_code_sessions:
      settings:
        ssh_command: ["C:/Windows/System32/OpenSSH/ssh.exe", "-F", "cfg"]
"""


@pytest.fixture(scope="module")
def probe():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="hermes-host-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / "claude_code_sessions", PACKAGE)
        (home / "config.yaml").write_text(CONFIG, encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home)}
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=hermes_cwd(),
                             capture_output=True, text=True, timeout=180)
        assert run.returncode == 0, run.stderr[-3000:]
        yield json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


def value(out, name):
    assert name in out, f"probe did not reach {name!r} (an earlier step failed): {sorted(out)}"
    step = out[name]
    assert "error" not in step, f"{name}: {step['error']}\n{step.get('trace', '')}"
    return step["value"]


def test_constructs_on_real_context(probe):
    assert probe["loaded"], "Hermes did not load the package"
    assert value(probe, "construct") is True


def test_registers_auxiliary_task_on_construction(probe):
    owned = value(probe, "aux_tasks_after_construct")
    assert len(owned) == 1, f"expected one auxiliary task of the plugin, got {owned}"


def test_watcher_intervals_are_fixed_constants_not_settings(probe):
    """k29: poll_s and sessions_s are no plugin settings; the host offers no config()."""
    assert value(probe, "intervals") == {"poll_s": 5, "sessions_s": 60, "host_config": False}


def test_ssh_command_reads_plugin_settings(probe):
    """k25: `HermesHost.ssh_command()` (tuple of strings) reads `ssh_command` from
    plugins.entries.claude_code_sessions.settings of the throwaway home's config.yaml."""
    assert value(probe, "ssh_command") == ["C:/Windows/System32/OpenSSH/ssh.exe", "-F", "cfg"]


def test_state_persists_in_throwaway_home(probe):
    assert value(probe, "state_file") == [{"ok": 1}]


def test_ask_model_through_own_auxiliary_task(probe):
    asked = value(probe, "ask_model")
    assert asked["text"] == "allow: passt"
    [call] = asked["calls"]
    assert {"role": "user", "content": "BEURTEILE DAS"} in call["messages"]
    assert call["task"] in value(probe, "aux_tasks_after_construct")


def test_wake_refused_without_permission_is_false(probe):
    assert value(probe, "wake_without_permission") is False


def test_wake_goes_through_inject_message(probe):
    woke = value(probe, "wake")
    assert woke["result"] is True
    [call] = woke["calls"]
    assert call["same_ctx"]
    assert (call["content"], call["role"], call["session_key"], call["origin"]) == ("alpha ist fertig", "user", KEY, None)


def test_notify_doubt_is_one_line_into_session(probe):
    notified = value(probe, "notify_doubt")
    assert notified["result"] is True
    [call] = notified["calls"]
    assert call["session_key"] == KEY
    assert "\n" not in call["content"] and "claude_inbox answer" in call["content"]


def test_spawn_runs_on_own_daemon_thread(probe):
    assert value(probe, "spawn") == {"alive": True, "daemon": True, "own_thread": True}


def test_hermes_unload_stops_thread(probe):
    unloaded = value(probe, "unload")
    assert unloaded["found"] is True
    assert unloaded["thread_alive"] is False, "loop thread survived Hermes' unload"
    assert unloaded["task_done"] and unloaded["task_cancelled"], "open task not cancelled on unload"


def test_background_work_keeps_the_profile_of_construction(probe):
    seen = value(probe, "profile_state")
    profile = seen["profile"]
    assert seen["caller"].startswith(profile + "/"), f"the override did not bind the profile: {seen}"
    assert seen["loop"] == seen["caller"], f"the plugin loop resolves state elsewhere: {seen['loop']}"
    assert seen["executor"] == seen["caller"], f"a to_thread call resolves state elsewhere: {seen['executor']}"
    assert [w.startswith(profile + "/") for w in seen["written"]] == [True], \
        f"state written outside the profile: {seen['written']}"


def test_background_work_does_not_run_as_plugin_load_worker(probe):
    seen = value(probe, "load_worker")
    profile = seen["profile"]
    assert seen["construct_marked"] is True, f"the probe did not build the host inside Hermes' load worker: {seen}"
    assert seen["caller"].startswith(profile + "/"), f"the override did not bind the profile: {seen}"
    assert [seen["loop"][0], seen["executor"][0]] == [False, False], \
        f"background work runs as Hermes' plugin load worker (loop, to_thread): {seen}"
    assert [seen["loop"][1], seen["executor"][1]] == [seen["caller"]] * 2, \
        f"background work lost the profile of construction: {seen}"

"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by
test_confirm_gate_contract.py. Writes one JSON object to the file named by argv[1]. Not a test module.

The plugin is loaded the way Hermes loads it (discover_and_load). Calls go through
`tools.calls.handle_function_call`, the entry that runs `pre_tool_call` hooks and Hermes' approval
(`request_tool_approval`) and then the handler. The approval dialog is answered by a callback set with
`tools.terminal_tool.set_approval_callback` (the per-thread slot the CLI uses; HERMES_INTERACTIVE=1 makes
Hermes ask there): it records what the user would have seen (description, command) and answers from a
script. The action is `claude_hosts accept_entries`: it only writes the registry file in the home, no ssh.
argv[2] is the approvals mode of config.yaml ("manual" or "off"), already written by the test.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID  # noqa: E402

os.environ["HERMES_INTERACTIVE"] = "1"
home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), f"refusing to run against {home}"

from hermes_cli.plugins import get_plugin_manager  # noqa: E402
from tools.calls import handle_function_call  # noqa: E402
from tools.registry import registry  # noqa: E402
from tools.terminal_tool import set_approval_callback  # noqa: E402

SID, OTHER_SID = "20261211_101500_ab12cd", "20261211_101500_ff99ee"
REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: Pflegt die Distribution Alpha
"""
out: dict = {}
asked: list[dict] = []   # every dialog Hermes put up, in order
answers: list[str] = []  # what the "user" answers next


def callback(command, description, **kwargs):
    asked.append({"command": command, "description": description, "kwargs": sorted(kwargs)})
    return answers.pop(0) if answers else "deny"


set_approval_callback(callback)
manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out["loaded"] = loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None)
out["hook_registered"] = len(manager._hooks.get("pre_tool_call", [])) >= 1
registry_file = home / "claude-code-sessions.yaml"
registry_file.write_text(REGISTRY, encoding="utf-8")


def entry(name):
    return {"name": name, "host": "box1", "path": f"/srv/dev/{name}", "description": f"Pflegt {name}"}


def args(*names, **extra):
    return {"action": "accept_entries", "entries": [entry(n) for n in names], **extra}


def call(a, *, call_id="call_0", session=SID, answer=None):
    """One model tool call through Hermes. Returns what happened: the raw result, the dialogs it caused, the file."""
    answers[:] = [answer] if answer is not None else []  # an answer nobody asked for must not wait for the next call
    before = len(asked)
    raw = handle_function_call("claude_hosts", a, task_id="t1", session_id=session, tool_call_id=call_id,
                               turn_id="u1")
    return {"raw": raw if isinstance(raw, str) else repr(raw)[:500], "asked": asked[before:],
            "file": registry_file.read_text(encoding="utf-8")}


def allowlist():
    from ruamel.yaml import YAML
    cfg = YAML(typ="safe").load((home / "config.yaml").read_text(encoding="utf-8")) or {}
    return cfg.get("command_allowlist") or []


def step(name):
    def wrap(fn):
        try:
            out[name] = {"value": fn()}
        except BaseException as exc:  # noqa: BLE001 - every failure is a result here
            out[name] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        return fn
    return wrap


if out["loaded"]:
    @step("preview")
    def _preview():
        return call(args("delta"))

    @step("no_preview")  # `confirm: true` for arguments nobody previewed
    def _no_preview():
        return call(args("ghost", confirm=True), call_id="call_x", answer="once")

    @step("approve_once")
    def _once():
        return call(args("delta", confirm=True), call_id="call_1", answer="once")

    @step("second_confirm")  # the preview was spent by the approval
    def _second():
        return call(args("delta", confirm=True), call_id="call_2", answer="once")

    @step("deny")
    def _deny():
        first = call(args("epsilon"))
        denied = call(args("epsilon", confirm=True), call_id="call_3", answer="deny")
        retry = call(args("epsilon", confirm=True), call_id="call_4", answer="once")
        return {"preview": first, "denied": denied, "retry": retry}

    @step("other_session")
    def _other():
        call(args("zeta"))
        return call(args("zeta", confirm=True), call_id="call_5", session=OTHER_SID, answer="once")

    @step("changed_args")
    def _changed():
        call(args("eta"))
        return call(args("eta", "iota", confirm=True), call_id="call_6", answer="once")

    @step("always")  # the same tool_call_id twice: the second must be asked again
    def _always():
        before = list(allowlist())
        call(args("theta"))
        first = call(args("theta", confirm=True), call_id="call_0", answer="always")
        after_first = list(allowlist())
        call(args("kappa"))
        second = call(args("kappa", confirm=True), call_id="call_0", answer="once")
        return {"first": first, "second": second, "before": before, "after_first": after_first,
                "after_second": list(allowlist())}

    @step("string_confirm_and_json_entries")  # the hook sees the arguments before Hermes repairs them
    def _string():
        gate = sys.modules["hermes_plugins.claude_code_sessions.confirm_gate"]
        call(args("lambda_"))
        raw_args = {"action": "accept_entries", "entries": json.dumps([entry("lambda_")]), "confirm": "true"}
        verdict = gate.pre_tool_call(tool_name="claude_hosts", args=raw_args, session_id=SID, tool_call_id="call_s")
        return {"action": (verdict or {}).get("action"), "rule_key": (verdict or {}).get("rule_key")}

    @step("without_hook")  # ctx.dispatch_tool of another plugin: registry.dispatch skips pre_tool_call
    def _without_hook():
        before = len(asked)
        res = registry.dispatch("claude_hosts", args("mu", confirm=True), session_id=SID, task_id="t1")
        return {"raw": res if isinstance(res, str) else repr(res)[:500], "asked": len(asked) - before,
                "file": registry_file.read_text(encoding="utf-8")}

    @step("string_confirm")  # `confirm: "true"` as a model may send it (Hermes repairs it before the handler)
    def _agent_path():
        call(args("nu"))
        return call(args("nu", confirm="true"), call_id="call_8", answer="once")

out["allowlist"] = allowlist()
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

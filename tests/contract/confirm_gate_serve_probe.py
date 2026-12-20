"""Runs in the pinned Hermes venv with cwd .dev/hermes-agent; driven by test_confirm_gate_serve.py.
Writes one JSON object to the file named by argv[1] (argv[2] = scratch root under .dev/test-homes).
Not a test module.

The whole way, with no provider and no Desktop: a real `hermes serve` (the argv Desktop spawns) with the plugin
enabled in a throwaway home, a scripted loopback model (Hermes' tests/fakes/fake_llm_provider.py) that calls
`claude_hosts accept_entries` first without and then, in the very next request, with `confirm: true` (what the
model did in the real run, k31), and Desktop-shaped WebSocket clients (Hermes' tests/e2e/core/terminal/
_gateway_client.py) that see the server's `approval` request and answer it. The action writes only the
registry file of the throwaway home.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID  # noqa: E402

root = Path(sys.argv[2]).resolve()
assert ".dev/test-homes/" in root.as_posix(), f"refusing to run in {root}"

from tests.e2e.core.terminal._gateway_client import Backend, etype  # noqa: E402  (Hermes' own test harness)
from tests.fakes.fake_llm_provider import Text, ToolCall  # noqa: E402

PACKAGE = Path(sys.argv[3]).resolve()
TAG_RE = re.compile(r"\bGATE-([a-z]+)-([a-z0-9]+)\b")
REGISTRY = ("hosts:\n  box1:\n    search_roots: [\"~/dev\"]\n    commands: [claude]\n"
            "entries:\n  alpha:\n    host: box1\n    path: /srv/dev/alpha\n    description: Pflegt Alpha\n")


def entry(name):
    return {"name": name, "host": "box1", "path": f"/srv/dev/{name}", "description": f"Pflegt {name}"}


def args(*names, **extra):
    return {"action": "accept_entries", "entries": [entry(n) for n in names], **extra}


# case -> (the tool calls the scripted model makes one after the other, the answers the "user" gives)
CASES = {
    "approve": ([args("sa"), args("sa", confirm=True)], ["once"]),
    "deny": ([args("sd"), args("sd", confirm=True)], ["deny"]),
    "nopreview": ([args("sn", confirm=True)], []),
    "always": ([args("sx"), args("sx", confirm=True), args("sy"), args("sy", confirm=True)], ["always", "once"]),
}


class Script:
    def __init__(self):
        self.results: dict[str, list[str]] = {}
        self._lock = threading.Lock()

    def __call__(self, record):
        messages = record["body"].get("messages") or []
        users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
        if not users:
            return Text("no user")
        match = TAG_RE.search(str(messages[users[-1]].get("content") or ""))
        if not match:
            return Text("no tag")
        case, tag = match.groups()
        done = [str(m.get("content") or "") for m in messages[users[-1] + 1:] if m.get("role") == "tool"]
        plan = CASES[case][0]
        if len(done) < len(plan):
            return ToolCall("claude_hosts", plan[len(done)])
        with self._lock:
            self.results[tag] = done
        return Text(f"DONE {tag}")


def drive(be, script, case):
    tag = case[:3] + "x"
    answers = list(CASES[case][1])
    client = be.connect(f"gate-{case}")
    created = client.call("session.create", cols=100, source="desktop")
    sid = created["session_id"]
    submitted = client.call("prompt.submit", session_id=sid, text=f"GATE-{case}-{tag} bitte")
    assert submitted.get("status") == "streaming", submitted
    seen, asked = 0, []
    import time
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        frames = client.snapshot()
        for frame in frames[seen:]:
            if frame.get("method") == "approval" and (frame.get("params") or {}).get("session_id") == sid:
                asked.append(frame["params"])
                client.respond(frame["id"], {"choice": answers.pop(0) if answers else "deny"})
        seen = len(frames)
        if any(etype(f) == "message.complete" and f["params"].get("session_id") == sid for f in frames):
            break
        time.sleep(0.05)
    else:
        raise AssertionError(f"{case}: turn did not complete\n{be.logs()}")
    return {"approvals": asked, "tool_results": script.results.get(tag, []),
            "file": (be.hermes_home / "claude-code-sessions.yaml").read_text(encoding="utf-8")}


out: dict = {}
script = Script()
be = Backend(root, script, extra_config=(
    "plugins:\n  enabled: [claude-code-sessions]\n"
    "approvals:\n  mode: manual\n  timeout: 60\n"))
(be.hermes_home / "plugins").mkdir(parents=True)
(be.hermes_home / "plugins" / PLUGIN_ID).symlink_to(PACKAGE)
(be.hermes_home / "claude-code-sessions.yaml").write_text(REGISTRY, encoding="utf-8")
be.start()
try:
    for case in CASES:
        try:
            out[case] = {"value": drive(be, script, case)}
        except BaseException as exc:  # noqa: BLE001
            out[case] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
    from ruamel.yaml import YAML
    cfg = YAML(typ="safe").load((be.hermes_home / "config.yaml").read_text(encoding="utf-8")) or {}
    out["allowlist"] = cfg.get("command_allowlist") or []
    out["logs"] = be.logs(40)
finally:
    be.stop()
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, default=str), encoding="utf-8")

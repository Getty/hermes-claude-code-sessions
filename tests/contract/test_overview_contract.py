"""The overview page's backend half at the pinned Hermes (card k106, docs/architecture.md 6.9,
docs/hermes-interfaces.md 8f).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway HERMES_HOME
under .dev/test-homes/ whose config.yaml enables the package (`plugins.enabled`) and whose plugins/ folder
links to the package in this repository. overview_probe.py loads the plugin as Hermes does and drives
Hermes' dashboard app in-process (FastAPI TestClient, loopback peer, no sign-in gate, the case where Hermes
checks no plugin WebSocket route, 8f.2). The home's registry names one host `box1`; its ssh is
tests/fake_ssh and its `claude` a fake that prints a fixed `claude agents --json` (found through the
throwaway HOME's ~/.bash_profile, like tests/unit/test_sessions.py). No real Claude Code session, nothing
leaves this machine, the maintainer's own Hermes home is never touched.

Not exercised on Windows, not against a real Desktop or Webapp session.

Decisions of the test writer (not of the maintainer); the worker takes these names:
- The package ships `claude_code_sessions/dashboard/manifest.json` (`name: claude-code-sessions`,
  `api: plugin_api.py`, `tab.hidden: true`) and `dashboard/plugin_api.py` exporting `router`.
- Routes under `/api/plugins/claude-code-sessions/`: `GET /overview` (the `Overview.snapshot()` of the
  calling profile's home: `{"status": "ok", "generatedAt", "hosts": [...]}`, field names in
  tests/unit/test_overview.py) and the WebSocket `/events`, whose first frame is the same object.
- `/events` checks credentials itself (Hermes' `web_server_chat._ws_auth_ok` and `_ws_request_is_allowed`,
  as the kanban plugin does) and refuses the handshake without them: nothing is accepted, no frame goes
  out. A foreign `Origin` is refused even with the token.
- A route that changes something is `POST` (or another non-GET verb): a GET on it is refused (`405`, or `404` as the pin's catch-all answers).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from fakes import (
    PLUGIN_ID,
    ROUTE_PREFIX,
    PLUGINS_ENABLED,
    PLUGINS_ENTRY,
    FAKE_SSH_WORDS,
    hermes_cwd,
    hermes_missing_reason,
    hermes_python,
    link_package,
    profile_path_line,
    ssh_command_setting,
    write_lf,
    write_script,
)

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "claude_code_sessions"
DEV = REPO / ".dev"
VENV_PYTHON = hermes_python()
PROBE = Path(__file__).with_name("overview_probe.py")
PREFIX = ROUTE_PREFIX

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
AGENTS = [
    {"id": "3f9a1c20", "pid": 48211, "cwd": "/srv/dev/alpha", "kind": "background", "startedAt": 1796700000000,
     "sessionId": "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90", "name": "hermes-alpha-1a2b", "state": "working",
     "status": "busy"},
    {"id": "c07be455", "pid": 48377, "cwd": "/srv/scratch", "kind": "interactive", "startedAt": 1796700100000,
     "sessionId": "7e1d94a3-2b6c-4f08-a5d7-91c4e0b83f26", "name": "scratch", "state": "blocked", "status": "idle",
     "waitingFor": "permission prompt"},
]
FAKE_CLAUDE = """#!/bin/sh
case "$1" in
  agents) cat "$FAKE_CLAUDE_AGENTS" ;;
  *) echo "fake claude: unexpected $*" >&2; exit 1 ;;
esac
"""


@pytest.fixture(scope="module")
def probe():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="overview-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / PLUGIN_ID, PACKAGE)
        user = home / "user-home"
        bindir = home / "bin"
        user.mkdir()
        bindir.mkdir()
        claude = bindir / "claude"
        write_script(claude, FAKE_CLAUDE)
        write_lf(user / ".bash_profile", profile_path_line(bindir))
        (home / "agents.json").write_text(json.dumps(AGENTS), encoding="utf-8")
        (home / "claude-code-sessions.yaml").write_text(REGISTRY, encoding="utf-8")
        (home / "config.yaml").write_text(
            PLUGINS_ENABLED + PLUGINS_ENTRY +
            '      settings:\n        ssh_command: %s\n' % ssh_command_setting(FAKE_SSH_WORDS), encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home), "HOME": str(user), "FAKE_CLAUDE_AGENTS": str(home / "agents.json")}
        env.pop("FAKE_SSH_MODE", None)
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=hermes_cwd(),
                             capture_output=True, text=True, timeout=300)
        assert run.returncode == 0 and result_file.exists(), (run.stdout[-1500:] + run.stderr[-3000:])
        yield json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


def value(out, name):
    assert out.get("loaded"), "Hermes did not load the package"
    assert name in out, f"probe did not reach {name!r}: {sorted(out)}"
    step = out[name]
    assert "error" not in step, f"{name}: {step['error']}\n{step.get('trace', '')}"
    return step["value"]


# --- the package's dashboard half ----------------------------------------------------------


def test_manifest_names_the_package_and_hides_the_tab():
    manifest = PACKAGE / "dashboard" / "manifest.json"
    assert manifest.is_file(), "claude_code_sessions/dashboard/manifest.json is missing"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["name"] == PLUGIN_ID
    assert data["label"] == "Claude Code Sessions"
    assert data["api"] == "plugin_api.py"
    assert data["tab"]["hidden"] is True, "the deprecated dashboard must show no empty tab"
    assert (PACKAGE / "dashboard" / data["api"]).is_file()
    assert "router" in (PACKAGE / "dashboard" / data["api"]).read_text(encoding="utf-8")


def test_the_dashboard_name_is_the_plugin_name():
    from ruamel.yaml import YAML

    yaml_name = YAML(typ="safe").load((PACKAGE / "plugin.yaml").read_text(encoding="utf-8"))["name"]
    assert yaml_name == PLUGIN_ID
    manifest = PACKAGE / "dashboard" / "manifest.json"
    assert manifest.is_file() and json.loads(manifest.read_text(encoding="utf-8"))["name"] == yaml_name


# --- mounted at the pin --------------------------------------------------------------------


def test_the_routes_are_mounted_under_the_plugin_prefix(probe):
    routes = {r["path"]: r for r in value(probe, "routes")}
    assert PREFIX + "/overview" in routes, sorted(routes)
    assert "GET" in routes[PREFIX + "/overview"]["methods"]
    assert PREFIX + "/events" in routes, sorted(routes)


def test_overview_without_a_token_is_refused(probe):
    assert any(r["path"] == PREFIX + "/overview" for r in value(probe, "routes")), "the /overview route is not mounted"
    assert value(probe, "overview_without_token") == 401


def test_overview_with_the_token_answers_for_the_homes_registry(probe):
    got = value(probe, "overview_with_token")
    assert got["status"] == 200, got
    data = got["json"]
    assert data["status"] == "ok" and isinstance(data["generatedAt"], int)
    [box1] = data["hosts"]
    assert box1["host"] == "box1" and box1["reachable"] is True and box1["error"] is None, box1
    found = {s["id"]: s for s in box1["sessions"]}
    assert set(found) == {"3f9a1c20", "c07be455"}
    alpha = found["3f9a1c20"]
    assert (alpha["name"], alpha["folder"], alpha["entry"], alpha["state"], alpha["status"]) == (
        "hermes-alpha-1a2b", "/srv/dev/alpha", "alpha", "working", "busy")
    assert alpha["startedAt"] == 1796700000000 and alpha["tracking"] == "foreign" and alpha["kind"] == "claude"
    assert alpha["sessionId"] == "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"
    blocked = found["c07be455"]
    assert blocked["entry"] is None and blocked["waitingFor"] == "permission prompt"


# --- the socket checks for itself ----------------------------------------------------------

REFUSED = (1008, 4401, 4403, 4408)  # a policy close before accept: 1008 as the kanban plugin, or Hermes' own 44xx


def refused(probe, name):
    """A refusal counts only on a route that exists (a missing route closes the handshake too) and ends in a
    policy close code, not a normal close."""
    assert any(r["path"] == PREFIX + "/events" for r in value(probe, "routes")), "the /events route is not mounted"
    got = value(probe, name)
    assert got["entered"] is False and got["frame"] is None, f"the socket opened: {got}"
    assert got["closed_with"] in REFUSED, f"closed with {got['closed_with']}, not a refusal {REFUSED}: {got}"


def test_the_socket_does_not_open_without_credentials_even_without_a_sign_in_gate(probe):
    refused(probe, "socket_without_credentials")


def test_the_socket_does_not_open_with_a_wrong_token(probe):
    refused(probe, "socket_with_wrong_token")


def test_the_socket_does_not_open_for_a_foreign_origin_even_with_the_token(probe):
    refused(probe, "socket_with_foreign_origin_and_token")


def test_the_socket_with_the_token_sends_the_overview_first(probe):
    got = value(probe, "socket_with_token")
    assert got["entered"] is True, got
    frame = got["frame"]
    assert frame["status"] == "ok" and [h["host"] for h in frame["hosts"]] == ["box1"], frame
    assert {s["id"] for s in frame["hosts"][0]["sessions"]} == {"3f9a1c20", "c07be455"}


# --- no state change by GET ----------------------------------------------------------------


def test_a_route_that_changes_something_refuses_get(probe):
    for path, info in value(probe, "get_on_non_get_routes").items():
        assert info["get"] in (404, 405), f"GET {path} (methods {info['methods']}) answered {info['get']}"
    routes = value(probe, "routes")
    assert [r for r in routes if r["path"].endswith("/overview")], "the overview route is missing"
    for r in routes:
        assert not ({"POST", "PUT", "PATCH", "DELETE"} & set(r["methods"]) and "GET" in r["methods"]), r

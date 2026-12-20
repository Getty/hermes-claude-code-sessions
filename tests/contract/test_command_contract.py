"""`/claude-sessions` at the pinned Hermes (card k111, docs/architecture.md 6.9, docs/hermes-interfaces.md 8f.5).

A subprocess runs the pinned Hermes (.dev/hermes-agent, venv .dev/venv) against a throwaway HERMES_HOME under
.dev/test-homes/ whose config.yaml enables the package (`plugins.enabled`) and whose plugins/ folder links to the
package in this repository; command_probe.py loads the plugin as Hermes does and reaches the command through
Hermes' own dispatch (`plugin_command_dispatch`, `plugins_dispatch`, `plugins.registered_plugin_command`) and
the Telegram menu builder (`commands_platforms`). The registry names two hosts; ssh is tests/fake_ssh and
`claude` a fake that prints a fixed `claude agents --json`. A second run sets FAKE_SSH_MODE=refused: every host is
unreachable and the command must say so in text. No real Claude Code session, nothing leaves this machine, the
maintainer's own Hermes home is never touched.

Not exercised on Windows, not against a real gateway, Telegram, Desktop or Mobile.

Decisions of the test writer (not of the maintainer); the worker takes these names (also in
tests/unit/test_command.py): command `claude-sessions`, `args_hint` `[host]`, no `busy_policy`; the answer layout
is the one of that file (a header line per host at column 0, indented lines under it).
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
PROBE = Path(__file__).with_name("command_probe.py")

REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
  box2:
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
    # hostile text (k114): an image tag spread over two fields, an HTML image tag, backticks that would close a fence
    {"id": "d1a2b3c4", "pid": 48400, "cwd": "/srv/b](http://example.invalid/x.png)", "kind": "background",
     "startedAt": 1796700200000, "sessionId": "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f", "name": "![a",
     "state": "working", "status": "busy"},
    {"id": "d5e6f7a8", "pid": 48401, "cwd": "/srv/<img src=http://example.invalid/y.png>", "kind": "background",
     "startedAt": 1796700210000, "sessionId": "2d3e4f5a-6b7c-4d8e-9f0a-1b2c3d4e5f60", "name": "na```me",
     "state": "working", "status": "busy"},
]
FAKE_CLAUDE = """#!/bin/sh
case "$1" in
  agents) cat "$FAKE_CLAUDE_AGENTS" ;;
  *) echo "fake claude: unexpected $*" >&2; exit 1 ;;
esac
"""


def run_probe(mode):
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="command-", dir=DEV / "test-homes"))
    try:
        (home / "plugins").mkdir()
        link_package(home / "plugins" / "claude_code_sessions", PACKAGE)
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
            'plugins:\n  enabled: ["claude_code_sessions"]\n  entries:\n    claude_code_sessions:\n'
            '      settings:\n        ssh_command: %s\n' % ssh_command_setting(FAKE_SSH_WORDS), encoding="utf-8")
        result_file = home / "result.json"
        env = {**os.environ, "HERMES_HOME": str(home), "HOME": str(user), "FAKE_CLAUDE_AGENTS": str(home / "agents.json")}
        env.pop("FAKE_SSH_MODE", None)
        if mode:
            env["FAKE_SSH_MODE"] = mode
        run = subprocess.run([str(VENV_PYTHON), str(PROBE), str(result_file)], env=env, cwd=hermes_cwd(),
                             capture_output=True, text=True, timeout=300)
        assert run.returncode == 0 and result_file.exists(), (run.stdout[-1500:] + run.stderr[-3000:])
        return json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.fixture(scope="module")
def probe():
    return run_probe(None)


@pytest.fixture(scope="module")
def probe_down():
    return run_probe("refused")


def value(out, name):
    assert out.get("loaded"), "Hermes did not load the package"
    assert name in out, f"probe did not reach {name!r}: {sorted(out)}"
    step = out[name]
    assert "error" not in step, f"{name}: {step['error']}\n{step.get('trace', '')}"
    return step["value"]


def header_lines(text):
    lines = text.splitlines()
    if len(lines) >= 3 and lines[0].startswith("```") and lines[-1] == "```":   # k114: the fence is checked below
        lines = lines[1:-1]
    return [l.split()[0] for l in lines if l.strip() and not l[0].isspace()]


def unfenced_lines(text):
    """The non-blank lines without the fence lines (the fence is checked by its own test)."""
    lines = text.splitlines()
    if len(lines) >= 3 and lines[0].startswith("```") and lines[-1] == "```":
        lines = lines[1:-1]
    return [l for l in lines if l.strip()]


# --- registered with Hermes ---------------------------------------------------------------------


def test_hermes_lists_the_command_for_the_plugin(probe):
    entry = value(probe, "registry")
    assert entry["plugin"] == "claude_code_sessions"
    assert entry["description"].strip() and entry["description"] != "Plugin command"
    assert entry["args_hint"] == "[host]"
    assert entry["busy_policy"] is None, "the command asks hosts over ssh: it waits for the turn like any other"


def test_the_telegram_menu_lists_claude_sessions(probe):
    menu = dict(map(tuple, value(probe, "telegram_menu")))
    assert "claude_sessions" in menu, sorted(menu)
    assert menu["claude_sessions"].strip()


# --- dispatched by Hermes' own plugin command dispatch -------------------------------------------


def test_dispatch_answers_one_block_per_host_with_the_sessions(probe):
    got = value(probe, "dispatch_all")
    assert got["registered"] == "claude-sessions"
    text = got["text"]
    assert header_lines(text) == ["box1", "box2"], text
    for word in ("3f9a1c20", "hermes-alpha-1a2b", "c07be455", "blocked (permission prompt)", "/srv/scratch", "foreign"):
        assert word in text, (word, text)
    assert "no sessions" not in text.split("box2")[0]
    box2 = text.split("box2", 1)[1]
    assert "3f9a1c20" in box2 and "c07be455" in box2     # fake ssh runs the same fake claude for both hosts


def test_the_telegram_spelling_resolves_to_the_command_and_takes_the_host_argument(probe):
    got = value(probe, "dispatch_telegram_spelling")
    assert got["registered"] == "claude-sessions"
    assert header_lines(got["text"]) == ["box1"], got["text"]


def test_a_host_argument_limits_the_answer(probe):
    assert header_lines(value(probe, "dispatch_one_host")["text"]) == ["box2"]


def test_an_unknown_host_is_one_line_naming_the_known_hosts(probe):
    text = value(probe, "dispatch_unknown_host")["text"]
    assert len(unfenced_lines(text)) == 1, text
    assert "nope" in text and "box1" in text and "box2" in text
    assert "Traceback" not in text


def test_hosts_that_do_not_answer_are_lines_not_errors(probe_down):
    text = value(probe_down, "dispatch_all")["text"]
    assert header_lines(text) == ["box1", "box2"], text
    for block in ("box1", "box2"):
        part = text.split(block, 1)[1].split("box2", 1)[0] if block == "box1" else text.split("box2", 1)[1]
        assert "unreachable" in part and "never" in part, text
    assert "Traceback" not in text


def test_every_answer_reaches_the_surface_as_one_fenced_block(probe, probe_down):
    """k114: Markdown surfaces would render a session name as a link; one fence keeps the text literal."""
    for out, name in ((probe, "dispatch_all"), (probe, "dispatch_one_host"), (probe, "dispatch_unknown_host"),
                      (probe_down, "dispatch_all")):
        lines = value(out, name)["text"].splitlines()
        assert len(lines) >= 3 and lines[0].startswith("```") and lines[-1] == "```", (name, lines)
        assert [i for i, l in enumerate(lines) if "```" in l] == [0, len(lines) - 1], (name, lines)


# --- the form depends on the surface the handler is called from (k114) -----------------------------------------------
# platform values at the pin v1.0.7 (364f6582): "cli" (cli.py:1327-1331), the session source "desktop" / "tui" for
# slash.exec and command.dispatch (tui_gateway/methods_tools_plugin_commands.py:29), `source.platform.value` for
# messaging (gateway/run_inbound_hooks.py:407). The probe calls the handler through Hermes' own
# `invoke_plugin_command` with the keywords of each surface; the surfaces themselves (a real CLI, Desktop, a
# gateway) are not started.


@pytest.mark.parametrize("name", ["dispatch_cli", "dispatch_tui", "dispatch_desktop"])
def test_the_local_plain_text_surfaces_get_plain_lines(probe, name):
    text = value(probe, name)["text"]
    assert not [l for l in text.splitlines() if l.strip().startswith("```")], text   # no fence line (a hostile name may hold backticks)
    assert header_lines(text) == ["box1", "box2"], text
    assert "3f9a1c20" in text and "/srv/scratch" in text


def test_an_unknown_host_is_one_plain_line_on_the_cli(probe):
    text = value(probe, "dispatch_unknown_host_cli")["text"]
    assert not text.strip().startswith("```") and len(text.splitlines()) == 1 and "nope" in text, text


@pytest.mark.parametrize("name", ["dispatch_all", "dispatch_slack", "dispatch_discord", "dispatch_no_platform"])
def test_messaging_and_a_handler_without_platform_get_one_fenced_block(probe, name):
    lines = value(probe, name)["text"].splitlines()
    assert len(lines) >= 3 and lines[0].startswith("```") and lines[-1] == "```", (name, lines)
    assert [i for i, l in enumerate(lines) if "```" in l] == [0, len(lines) - 1], (name, lines)


@pytest.mark.parametrize("name", ["dispatch_all", "dispatch_cli", "dispatch_tui", "dispatch_desktop",
                                  "dispatch_slack", "dispatch_discord", "dispatch_no_platform"])
def test_no_answer_holds_a_match_of_the_pinned_image_tag_patterns(probe, name):
    """`extract_images` of the pinned gateway ignores fences; the hostile sessions of AGENTS spread a tag over two
    fields and put an HTML one in a folder. The text must still show them (only no longer as a tag)."""
    import re

    md, html = value(probe, "image_patterns")
    text = value(probe, name)["text"]
    assert re.findall(md, text) == [] and re.findall(html, text) == [], text
    assert "example.invalid/x.png" in text and "example.invalid/y.png" in text, text

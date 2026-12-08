"""Session management: list, address, start, stop, remove (docs/architecture.md 6.1, 6.2).

ssh is replaced by tests/fake_ssh. `claude` is a fake starter in a directory that the
throwaway home's ~/.bash_profile puts first on PATH (the remote command runs in a login
shell, which would otherwise reset PATH). The fake logs its argv and cwd as JSON lines into
$FAKE_CLAUDE_LOG and answers by $FAKE_CLAUDE_MODE; no real Claude Code session is started.
The module is imported inside each test: a missing claude_code_sessions.sessions must fail
the tests, not skip them.

Decisions of the test writer (not of the maintainer):
- `sessions_for(entry, sessions, home=None)`: `home` is the machine's home directory used to
  resolve a leading `~` in `entry.path`; without it a `~` path matches nothing.
- `start(...)` takes the extra keyword `hook_settings` (the `--settings` value), because
  `start_argv` needs it and the brief's `start` signature does not carry it. The model comes
  from `entry.model`.
"""
import json
import os
import re
import stat
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
FAKE_SSH = str(HERE.parent / "fake_ssh")
FIXTURE = HERE / "fixtures" / "agents.json"
HOST = "box1"

FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\\n")
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if sys.argv[1:2] == ["agents"]:
    sys.stdout.write(open(os.environ["FAKE_CLAUDE_AGENTS"]).read())
elif mode == "untrusted":
    sys.stderr.write("Error: Workspace not trusted. Open it once with claude to trust it.\\n")
    sys.exit(1)
elif mode == "broken":
    sys.stderr.write("Error: unknown option '--bg'\\n")
    sys.exit(1)
elif mode == "garbled":
    sys.stdout.write("started something\\n")
elif sys.argv[1:2] == ["stop"] or sys.argv[1:2] == ["rm"]:
    pass
else:
    sys.stdout.write("backgrounded \\u00b7 4d925968\\n")
"""


def sessions_mod():
    from claude_code_sessions import sessions

    return sessions


def remote_mod():
    from claude_code_sessions import remote

    return remote


def registry_mod():
    from claude_code_sessions import registry

    return registry


@pytest.fixture(autouse=True)
def fake_claude(tmp_path, monkeypatch):
    home = tmp_path / "home"
    bindir = tmp_path / "bin"
    work = home / "dev" / "proj"
    for d in (home, bindir, work):
        d.mkdir(parents=True)
    claude = bindir / "claude"
    claude.write_text(FAKE_CLAUDE)
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
    (home / ".bash_profile").write_text('export PATH="%s:$PATH"\n' % bindir)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "claude.log"))
    monkeypatch.setenv("FAKE_CLAUDE_AGENTS", str(FIXTURE))
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_CLAUDE_MODE", raising=False)
    return tmp_path


def make_remote():
    return remote_mod().Remote(host=HOST, ssh=(FAKE_SSH,))


def entry(path):
    return registry_mod().Entry(name="proj", host=HOST, path=path, description="d")


def claude_calls(tmp_path):
    return [json.loads(line) for line in (tmp_path / "claude.log").read_text().splitlines()]


def start_kwargs(**over):
    kw = dict(command="claude", permission_mode="auto", name="hermes-proj-1a2b",
              hook_settings='{"hooks": {}}')
    kw.update(over)
    return kw


# ---- parsing and listing ---------------------------------------------------------------------

def test_parse_agents_fixture_fields():
    parsed = sessions_mod().parse_agents(FIXTURE.read_text())

    assert [s.id for s in parsed] == ["3f9a1c20", "c07be455", "9d42e8a1", "5be0d7f3",
                                      "6e0b4d72", "a3f81c06", "e7c20d94", "52b9e6af", "0d8c3f51"]
    first, blocked = parsed[0], parsed[1]
    assert first.session_id == "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"
    assert (first.cwd, first.kind, first.name) == ("/home/user/dev/alpha", "background", "hermes-alpha-1a2b")
    assert (first.state, first.status, first.pid) == ("working", "busy", 48211)
    assert first.waiting_for is None
    assert (blocked.state, blocked.status, blocked.waiting_for) == ("blocked", "idle", "permission prompt")


def test_parse_agents_tolerates_missing_fields():
    parsed = sessions_mod().parse_agents(FIXTURE.read_text())

    bare = parsed[2]  # fixture entry without pid, status and waitingFor
    assert bare.id == "9d42e8a1"
    assert (bare.pid, bare.status, bare.waiting_for) == (None, None, None)
    assert bare.state == "done"

    [only_id] = sessions_mod().parse_agents('[{"id": "aabbccdd"}]')
    assert only_id.id == "aabbccdd"
    assert (only_id.session_id, only_id.cwd, only_id.kind, only_id.name, only_id.state,
            only_id.status, only_id.waiting_for, only_id.pid) == (None,) * 8


def test_parse_agents_empty_list():
    assert sessions_mod().parse_agents("[]") == []


def test_list_sessions_runs_claude_agents_json(fake_claude):
    parsed = sessions_mod().list_sessions(make_remote())

    assert [s.id for s in parsed] == ["3f9a1c20", "c07be455", "9d42e8a1", "5be0d7f3",
                                      "6e0b4d72", "a3f81c06", "e7c20d94", "52b9e6af", "0d8c3f51"]
    assert [c["argv"] for c in claude_calls(fake_claude)] == [["agents", "--json"]]


# ---- addressing by folder --------------------------------------------------------------------

def test_sessions_for_matches_absolute_path():
    sessions = sessions_mod().parse_agents(FIXTURE.read_text())

    found = sessions_mod().sessions_for(entry("/home/user/dev/alpha"), sessions)

    assert [s.id for s in found] == ["3f9a1c20", "9d42e8a1"]


def test_sessions_for_resolves_tilde_against_home():
    sessions = sessions_mod().parse_agents(FIXTURE.read_text())

    found = sessions_mod().sessions_for(entry("~/dev/beta"), sessions, home="/home/user")

    assert [s.id for s in found] == ["c07be455"]


def test_sessions_for_is_exact_not_prefix():
    sessions = sessions_mod().parse_agents(FIXTURE.read_text())

    assert sessions_mod().sessions_for(entry("/home/user/dev/alph"), sessions) == []
    assert sessions_mod().sessions_for(entry("/home/user/dev"), sessions) == []


def test_sessions_for_tilde_without_home_matches_nothing():
    sessions = sessions_mod().parse_agents(FIXTURE.read_text())

    assert sessions_mod().sessions_for(entry("~/dev/beta"), sessions) == []


# ---- names and argv --------------------------------------------------------------------------

def test_new_session_name_format_and_variation():
    names = {sessions_mod().new_session_name("proj") for _ in range(30)}

    assert all(re.fullmatch(r"hermes-proj-[0-9a-f]{4}", n) for n in names)
    assert len(names) > 1


def test_start_argv_prompt_after_separator():
    # In the spike a prompt placed after --allowedTools was read as that flag's value.
    argv = sessions_mod().start_argv(
        "claude", name="hermes-proj-1a2b", permission_mode="auto",
        hook_settings='{"hooks": {}}', prompt="do the thing", model=None)

    assert argv == ["claude", "--bg", "-n", "hermes-proj-1a2b", "--permission-mode", "auto",
                    "--settings", '{"hooks": {}}', "--", "do the thing"]


def test_start_argv_model_before_separator():
    argv = sessions_mod().start_argv(
        "claude_with_x", name="n", permission_mode="plan", hook_settings="s",
        prompt="--model evil", model="sonnet")

    assert argv == ["claude_with_x", "--bg", "-n", "n", "--permission-mode", "plan",
                    "--settings", "s", "--model", "sonnet", "--", "--model evil"]
    assert argv.index("--model") < argv.index("--")


# ---- start, over the ssh layer ---------------------------------------------------------------

def test_backgrounded_id_parsed(fake_claude):
    home = Path(os.environ["HOME"])

    short_id = sessions_mod().start(make_remote(), entry("~/dev/proj"), "go",
                                    **start_kwargs())

    assert short_id == "4d925968"
    [call] = claude_calls(fake_claude)
    assert Path(call["cwd"]).resolve() == (home / "dev" / "proj").resolve()


def test_start_uses_start_argv_with_entry_model(fake_claude):
    e = entry("/tmp")
    e.model = "sonnet"

    sessions_mod().start(make_remote(), e, "go", **start_kwargs(permission_mode="plan"))

    [call] = claude_calls(fake_claude)
    # the fake logs sys.argv[1:], so the command at index 0 of start_argv is not part of it
    assert call["argv"] == sessions_mod().start_argv(
        "claude", name="hermes-proj-1a2b", permission_mode="plan",
        hook_settings='{"hooks": {}}', prompt="go", model="sonnet")[1:]
    assert call["argv"][-2:] == ["--", "go"]


def test_start_prompt_is_one_argument_after_separator(fake_claude):
    victim = fake_claude / "x"
    victim.write_text("keep")
    prompt = "a b'; rm -rf x $HOME \"q\"\nline2"

    sessions_mod().start(make_remote(), entry(str(fake_claude)), prompt, **start_kwargs())

    [call] = claude_calls(fake_claude)
    assert call["argv"][-2:] == ["--", prompt]
    assert call["argv"].count(prompt) == 1
    assert victim.read_text() == "keep"
    # what ssh received: one shell-quoted command string, the prompt not as a loose word
    [sent] = [json.loads(l) for l in (fake_claude / "ssh.log").read_text().splitlines()]
    assert sent[-2] == "--" and len(sent[-1]) > 0 and sent[-1].startswith("bash -lc ")


def test_untrusted_start_raises_untrusted(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "untrusted")
    s = sessions_mod()

    with pytest.raises(s.StartError) as info:
        s.start(make_remote(), entry("/tmp"), "go", **start_kwargs())

    assert info.value.kind == "untrusted"
    assert "Workspace not trusted" in str(info.value)


def test_failed_start_raises_failed(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "broken")
    s = sessions_mod()

    with pytest.raises(s.StartError) as info:
        s.start(make_remote(), entry("/tmp"), "go", **start_kwargs())

    assert info.value.kind == "failed"
    assert "unknown option" in str(info.value)


def test_start_without_backgrounded_line_raises_failed(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "garbled")
    s = sessions_mod()

    with pytest.raises(s.StartError) as info:
        s.start(make_remote(), entry("/tmp"), "go", **start_kwargs())

    assert info.value.kind == "failed"


# ---- stop, remove, MCP dialog ----------------------------------------------------------------

def test_stop_and_remove_run_claude_with_id(fake_claude):
    s = sessions_mod()

    assert s.stop(make_remote(), "4d925968") is None
    assert s.remove(make_remote(), "4d925968") is None

    assert [c["argv"] for c in claude_calls(fake_claude)] == [["stop", "4d925968"], ["rm", "4d925968"]]


BAD_IDS = ["--all", "4d925968; x", "ABCDEF12", "", "4d92596"]


def ssh_calls(tmp_path):
    log = tmp_path / "ssh.log"
    return log.read_text() if log.exists() else ""


@pytest.mark.parametrize("bad", BAD_IDS)
@pytest.mark.parametrize("verb", ["stop", "remove"])
def test_stop_and_remove_reject_malformed_id_without_ssh(fake_claude, verb, bad):
    with pytest.raises(ValueError):
        getattr(sessions_mod(), verb)(make_remote(), bad)

    assert ssh_calls(fake_claude) == ""


@pytest.mark.parametrize("mode", ["rm -rf x", "--bg", "", "AUTO", "yolo"])
def test_start_rejects_unknown_permission_mode_without_ssh(fake_claude, mode):
    with pytest.raises(ValueError):
        sessions_mod().start(make_remote(), entry("/tmp"), "go", **start_kwargs(permission_mode=mode))

    assert ssh_calls(fake_claude) == ""


def test_mcp_dialog_detected():
    s = sessions_mod()
    stuck = "\x1b[2J\x1b[1m2 new MCP servers found in this project\x1b[0m\n  1. Use\n"

    assert s.looks_stuck_on_mcp_dialog(stuck) is True
    assert s.looks_stuck_on_mcp_dialog("Working on the task...\n> ready\n") is False
    assert s.looks_stuck_on_mcp_dialog("") is False

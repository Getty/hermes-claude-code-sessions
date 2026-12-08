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
elif mode == "untrusted_real":
    sys.stderr.write("Workspace not trusted. Run `claude` in /tmp/x once and accept the trust prompt, then retry.\\n")
    sys.exit(1)
elif mode == "bypass":
    sys.stderr.write("--bg with bypassPermissions requires accepting the disclaimer first. Run claude "
                     "--dangerously-skip-permissions interactively once.\\n")
    sys.exit(1)
elif mode == "broken":
    sys.stderr.write("Error: unknown option '--bg'\\n")
    sys.exit(1)
elif mode == "garbled":
    sys.stdout.write("started something\\n")
elif sys.argv[1:2] == ["logs"]:
    sys.stdout.write(os.environ.get("FAKE_CLAUDE_LOGS", ""))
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


def test_start_argv_append_system_prompt_before_separator_after_the_other_options():
    # k69 V6: the note travels as --append-system-prompt; the prompt stays the last argument after `--`
    argv = sessions_mod().start_argv(
        "claude", name="n", permission_mode="auto", hook_settings="s", prompt="do it", model="sonnet",
        append_system_prompt="I am not at this terminal.")

    assert argv == ["claude", "--bg", "-n", "n", "--permission-mode", "auto", "--settings", "s",
                    "--model", "sonnet", "--append-system-prompt", "I am not at this terminal.",
                    "--", "do it"]


def test_start_argv_without_append_system_prompt_has_no_such_option():
    argv = sessions_mod().start_argv(
        "claude", name="n", permission_mode="auto", hook_settings="s", prompt="p", model=None,
        append_system_prompt=None)

    assert "--append-system-prompt" not in argv
    assert argv[-2:] == ["--", "p"]


def test_start_argv_system_prompt_text_starting_with_dashes_stays_its_value():
    argv = sessions_mod().start_argv(
        "claude", name="n", permission_mode="auto", hook_settings="s", prompt="--x",
        model=None, append_system_prompt="--bg -- evil")

    i = argv.index("--append-system-prompt")
    assert argv[i + 1] == "--bg -- evil" and i + 1 < argv.index("--", i + 2)
    assert argv[-2:] == ["--", "--x"]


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


def test_start_passes_append_system_prompt_through(fake_claude):
    note = "I am not at this terminal.\nAsk me as plain text; 'quotes' $HOME \"x\""

    sessions_mod().start(make_remote(), entry("/tmp"), "go", append_system_prompt=note, **start_kwargs())

    [call] = claude_calls(fake_claude)
    assert call["argv"] == sessions_mod().start_argv(
        "claude", name="hermes-proj-1a2b", permission_mode="auto", hook_settings='{"hooks": {}}',
        prompt="go", model=None, append_system_prompt=note)[1:]
    assert call["argv"][call["argv"].index("--append-system-prompt") + 1] == note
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


def test_untrusted_start_with_the_recorded_stderr_raises_untrusted(fake_claude, monkeypatch):
    """k68: the stderr of Claude Code 2.1.339 (survey), not the older wording of the fake above."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "untrusted_real")
    s = sessions_mod()

    with pytest.raises(s.StartError) as info:
        s.start(make_remote(), entry("/tmp"), "go", **start_kwargs())

    assert info.value.kind == "untrusted"


def test_bypass_disclaimer_start_raises_its_own_kind(fake_claude, monkeypatch):
    """k68: --bg with bypassPermissions is refused until the disclaimer was accepted once by hand;
    that is not "untrusted" (writing the trust key would not help) and not a plain "failed"."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "bypass")
    s = sessions_mod()

    with pytest.raises(s.StartError) as info:
        s.start(make_remote(), entry("/tmp"), "go", **start_kwargs())

    assert info.value.kind == "bypass_disclaimer"
    assert "disclaimer" in str(info.value)


NOT_LOGGED_IN = [
    "Not logged in \u00b7 Please run /login\n",
    "\x1b[2J\x1b[1mNot logged in\x1b[0m \u00b7 Please run /login\n",
    # words placed with cursor moves instead of spaces, as `claude logs` draws them (see the MCP rule)
    "\x1b[2J\x1b[1;1HNot\x1b[5Glogged\x1b[12Gin\x1b[16G\u00b7\x1b[18GPlease\x1b[25Grun\x1b[29G/login\x1b[30;1H",
]


@pytest.mark.parametrize("logs", NOT_LOGGED_IN, ids=["plain", "styled", "cursor_moves"])
def test_not_logged_in_is_seen_in_the_logs(logs):
    assert sessions_mod().not_logged_in(logs) is True


@pytest.mark.parametrize("logs", [
    "",
    "\x1b[2J> Working on the task...\n\u25cf Reading file 1\n",
    (HERE / "fixtures" / "mcp-dialog-one.raw").read_bytes().decode("utf-8"),
    (HERE / "fixtures" / "mcp-dialog-many.raw").read_bytes().decode("utf-8"),
], ids=["empty", "working", "mcp_one", "mcp_many"])
def test_not_logged_in_is_false_for_other_logs(logs):
    assert sessions_mod().not_logged_in(logs) is False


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


# ---- the MCP-servers dialog: real recordings (k26) --------------------------------------------
# fixtures/mcp-dialog-one.raw and fixtures/mcp-dialog-many.raw are `claude logs <id>` of background
# sessions held by the dialog, recorded live with Claude Code 2.1.339 (docs/acceptance.md, Befund
# k26), bytes as printed, escape sequences kept; only the server names of the several-server screen
# are replaced. The words are placed with cursor moves (ESC[<n>G): there are no spaces in the bytes.
#   one server:  "New MCP server found in this project: <name>", a notice, three choices ("Use this
#                MCP server", "Use this and all future MCP servers in this project", "Continue
#                without using this MCP server", NOT numbered), footer "Enter to confirm . Esc to reject"
#   several:     "<N> new MCP servers found in this project", "Select any you wish to enable.", the
#                notice, a checkbox list ("[x] name", at most five visible, a scroll arrow), "Enable
#                selected", footer "Space to select . Esc to reject all"
# What the detector may rely on: the dialog is the last screen of the logs. A dialog answered, a
# phrase in a prompt or in prose is followed by other output.
FIXTURES = HERE / "fixtures"
ONE = (FIXTURES / "mcp-dialog-one.raw").read_bytes().decode("utf-8")
MANY = (FIXTURES / "mcp-dialog-many.raw").read_bytes().decode("utf-8")
WORK_OUTPUT = "".join("\x1b[2m\u25cf Reading file %d\x1b[0m\r\r\n  Edit(src/mod%d.py)\r\r\n" % (i, i) for i in range(40))
SCROLLBACK = "\x1b[2J> Bring die Tests gruen\r\r\n" + WORK_OUTPUT
CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def stripped(text):  # as k16 saw it: the cursor moves are gone, so are the spaces
    return CSI.sub("", text)


def test_the_recordings_hold_the_two_forms():
    """Guard for the fixtures: a re-recording that changes the dialog must be noticed here."""
    assert "NewMCPserverfoundinthisproject:" in stripped(ONE)
    assert "Usethisandallfuture" in stripped(ONE)
    assert "newMCPserversfoundinthisproject" in stripped(MANY)
    assert "Selectanyyouwishtoenable." in stripped(MANY) and "Enableselected" in stripped(MANY)
    assert " new MCP" not in MANY and "New MCP" not in ONE, "the bytes carry cursor moves, not spaces"


@pytest.mark.parametrize("text", [
    ONE,
    MANY,
    stripped(ONE),
    stripped(MANY),
    SCROLLBACK + ONE,
    SCROLLBACK + MANY,
    SCROLLBACK + stripped(MANY),
    "> Why does 'No new MCP servers found.' appear?\r\r\n" + WORK_OUTPUT + ONE,
], ids=["one", "many", "one_escapes_removed", "many_escapes_removed", "one_after_scrollback",
        "many_after_scrollback", "many_escapes_removed_after_scrollback", "earlier_mention_then_dialog"])
def test_mcp_dialog_detected_as_the_last_screen(text):
    assert sessions_mod().looks_stuck_on_mcp_dialog(text) is True


@pytest.mark.parametrize("text", [
    ONE + "\x1b[2J\u25cf Hello!\r\r\n> ready\r\r\n",
    MANY + "\x1b[2J\u25cf Hello!\r\r\n> ready\r\r\n",
    ONE + WORK_OUTPUT,
    MANY + WORK_OUTPUT,
    stripped(ONE) + WORK_OUTPUT,
    stripped(MANY) + WORK_OUTPUT,
    "\x1b[2J> Claude, say what is up\r\r\nNo new MCP servers found.\r\r\n" + WORK_OUTPUT,
    '\x1b[2J> a session hangs on the "7 new MCP servers found in this project" dialog\r\r\n' + WORK_OUTPUT,
    '> a session hangs on the "New MCP server found in this project: alpha" dialog\r\r\n\u25cf Reading file 1\r\r\n',
    '> no "7 new MCP servers found in this project" please\r\r\n\u25cf Okay.\r\r\n> ready\r\r\n',
    "\x1b[2J> Notes on 7newMCPserversfoundinthisproject\r\r\n" + WORK_OUTPUT,
    "\x1b[2J> Working on the new MCP tool for the server\r\r\nfound 3 files in this project\r\r\n",
    "Es gibt neue Server; the MCP config was found\r\r\n",
    "\x1b[1mDone.\x1b[0m\r\r\n> ready\r\r\n",
    "",
], ids=["one_answered", "many_answered", "one_then_output", "many_then_output", "one_stripped_then_output",
        "many_stripped_then_output", "prose_then_output", "plural_quote_then_output",
        "single_quote_then_output", "quote_then_reply", "spaceless_quote", "words_apart", "prose",
        "plain", "empty"])
def test_mcp_dialog_not_detected_unless_it_is_the_last_screen(text):
    assert sessions_mod().looks_stuck_on_mcp_dialog(text) is False



def test_read_logs_returns_claude_logs_output(fake_claude, monkeypatch):
    logs = "\x1b7\x1b8\n\x1b[3G\x1b[1mNew\x1b[7GMCP\x1b[22m\n"  # escapes stay (no CR: the fake claude's text mode)
    monkeypatch.setenv("FAKE_CLAUDE_LOGS", logs)

    text = sessions_mod().read_logs(make_remote(), "4d925968")

    assert text == logs
    assert [c["argv"] for c in claude_calls(fake_claude)] == [["logs", "4d925968"]]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_read_logs_rejects_malformed_id_without_ssh(fake_claude, bad):
    with pytest.raises(ValueError):
        sessions_mod().read_logs(make_remote(), bad)

    assert ssh_calls(fake_claude) == ""


def test_read_logs_failure_raises_session_error(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "broken")
    s = sessions_mod()

    with pytest.raises(s.SessionError):
        s.read_logs(make_remote(), "4d925968")


# ---- remote_home without `printenv` (k40, S7) ---------------------------------------------------
# Hermes' install-time scan rates any `printenv` as `dump_all_env` (high), which alone makes the plugin
# CAUTION. The home must come from the host some other way.


def run_spy(monkeypatch):
    """Record the argv remote.run is given for the call, then run it for real (through fake_ssh)."""
    seen = []
    real = remote_mod().run

    def spy(remote, argv, **kw):
        seen.append(list(argv))
        return real(remote, argv, **kw)

    monkeypatch.setattr(remote_mod(), "run", spy)
    return seen


def test_remote_home_runs_no_printenv_and_returns_the_hosts_home(fake_claude, monkeypatch):
    seen = run_spy(monkeypatch)

    home = sessions_mod().remote_home(make_remote())

    assert home == str(fake_claude / "home")
    [argv] = seen
    assert not any("printenv" in word for word in argv), argv


@pytest.mark.parametrize("done", [(1, "", "boom"), (0, "\n", ""), (0, "relative\n", "")])
def test_remote_home_still_rejects_failure_empty_and_relative_output(monkeypatch, done):
    monkeypatch.setattr(remote_mod(), "run", lambda remote, argv, **kw: remote_mod().Completed(*done))

    with pytest.raises(sessions_mod().SessionError):
        sessions_mod().remote_home(make_remote())


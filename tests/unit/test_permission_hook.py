"""The approval hook on a machine (docs/architecture.md 6.4): script, settings and spool.

Two layers. The hook script is run directly with `sh`, the way Claude Code runs it: the hook
JSON on stdin, HOME in tmp_path, HCCS_HOOK_TIMEOUT small. The test plays Hermes: it waits for
spool/<id>.req and writes spool/<id>.ans. install, pending and answer go through tests/fake_ssh
(ssh replaced by a local `sh -c`); no real Claude Code session is started. The module is imported
inside each test: a missing claude_code_sessions.permissions must fail the tests, not skip them.

Hook input format: Claude Code hooks reference (code.claude.com/docs/en/hooks, PermissionRequest,
read through Context7): common fields session_id, transcript_path, cwd, permission_mode,
hook_event_name "PermissionRequest", plus tool_name, tool_input and the optional
permission_suggestions array (no tool_use_id). The answer is the decision object; for deny it
may carry `message`.

Decisions of the test writer (not of the maintainer):
- <id> is made by the hook, unique per request (also for two requests at the same moment), and
  consists of [A-Za-z0-9._-] only. The .req is the hook input plus `received_at`.
- The hook prints the content of <id>.ans unchanged, so what `answer` writes is the hook output:
  allow -> decision {"behavior": "allow"}; deny -> {"behavior": "deny"} plus "message" only when a
  message is given; allow ignores the message (Claude Code reads `message` for deny only).
- The hook removes <id>.req and <id>.ans on every end, also after the timeout, so `pending` never
  lists a request nobody waits for any more.
- pending: sorted by received_at then id; a missing spool directory is an empty list; a .req that
  is not valid JSON (half written) or any file not ending in `.req` is skipped, never an error.
- answer validates id (^[A-Za-z0-9._-]+$, not "." or "..") and behavior before any ssh call.
- The spool directory is made by install and, for a fresh HOME, also by the hook itself.
- The settings `timeout` is the hook timeout default (600 s) plus 30 s = 630.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fakes import bash_path, FAKE_SSH_WORDS, posix_only, sh_words


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PACKAGE = ROOT / "claude_code_sessions"
HOOK = PACKAGE / "remote_files" / "permission-hook.sh"
SETTINGS = PACKAGE / "remote_files" / "hook-settings.json"
HOST = "box1"
ID_CHARS = re.compile(r"[A-Za-z0-9._-]+")

HOOK_INPUT = {
    "session_id": "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90",
    "transcript_path": "/tmp/t.jsonl",
    "cwd": "/srv/work/proj",
    "permission_mode": "manual",
    "hook_event_name": "PermissionRequest",
    "tool_name": "Bash",
    "tool_input": {"command": "touch erlaubt.txt", "description": "Datei anlegen"},
    "permission_suggestions": [
        {"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": "touch erlaubt.txt"}],
         "behavior": "allow", "destination": "localSettings"}],
}
ALLOW = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                "decision": {"behavior": "allow"}}}


def permissions_mod():
    from claude_code_sessions import permissions

    return permissions


def remote_mod():
    from claude_code_sessions import remote

    return remote


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    return h


def make_remote():
    return remote_mod().Remote(host=HOST, ssh=FAKE_SSH_WORDS)


def hook_dir(home):
    return home / ".local" / "state" / "hermes-claude-code-sessions"


def spool(home):
    return hook_dir(home) / "spool"


def ssh_log(tmp_path):
    log = tmp_path / "ssh.log"
    return log.read_text() if log.exists() else ""


def package_version():
    text = (PACKAGE / "plugin.yaml").read_text()
    return re.search(r"^version:\s*['\"]?([^'\"\s]+)", text, re.M).group(1)


def close_stdin(proc):
    """Send EOF and drop the handle: communicate() before CPython 3.13.10 flushes a closed stdin
    and raises "I/O operation on closed file"; with stdin None it leaves stdin alone."""
    proc.stdin.close()
    proc.stdin = None


# ---- the hook script -------------------------------------------------------------------------

def start_hook(home, payload=None, timeout="2", argv=None, env=None):
    assert HOOK.is_file(), "missing %s" % HOOK
    env = dict(os.environ, HOME=str(home), HCCS_HOOK_TIMEOUT=timeout, **(env or {}))
    proc = subprocess.Popen(argv or [*sh_words(), str(HOOK)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    proc.stdin.write(json.dumps(HOOK_INPUT if payload is None else payload))
    close_stdin(proc)
    return proc


def wait_for_reqs(home, count=1, seconds=5):
    deadline = time.time() + seconds
    while time.time() < deadline:
        found = sorted(spool(home).glob("*.req")) if spool(home).is_dir() else []
        if len(found) >= count:
            return found
        time.sleep(0.05)
    raise AssertionError("no %d .req file in %s within %ss" % (count, spool(home), seconds))


def hermes_answers(req: Path, body: dict):
    """What Hermes does: write the answer file, atomically."""
    ans = req.with_suffix(".ans")
    tmp = req.with_suffix(".ans.tmp")
    tmp.write_text(json.dumps(body))
    tmp.rename(ans)


def finish(proc, seconds=10):
    try:
        out, err = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise AssertionError("the hook did not end within %ss" % seconds)
    return proc.returncode, out, err


def test_hook_returns_answer_json(home):
    proc = start_hook(home, timeout="30")  # a fresh HOME: the hook makes the spool itself
    [req] = wait_for_reqs(home)

    asked = json.loads(req.read_text())
    assert ID_CHARS.fullmatch(req.stem)
    assert asked["tool_name"] == "Bash"
    assert asked["tool_input"] == HOOK_INPUT["tool_input"]
    assert asked["session_id"] == HOOK_INPUT["session_id"]
    assert asked["cwd"] == HOOK_INPUT["cwd"]
    assert asked["permission_suggestions"] == HOOK_INPUT["permission_suggestions"]
    assert isinstance(asked["received_at"], str) and asked["received_at"]

    hermes_answers(req, ALLOW)
    rc, out, _err = finish(proc)

    assert rc == 0
    assert json.loads(out) == ALLOW


def test_hook_passes_deny_with_message_unchanged(home):
    deny = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                   "decision": {"behavior": "deny", "message": "nicht ohne Review"}}}
    proc = start_hook(home, timeout="30")
    [req] = wait_for_reqs(home)

    hermes_answers(req, deny)
    rc, out, _err = finish(proc)

    assert rc == 0
    assert json.loads(out) == deny


def test_hook_keeps_awkward_tool_input_intact(home):
    command = "echo 'a\"b' \"$(whoami)\" `id`\nprintf '%s\\n' \\\\ äöü ✓ {}"
    payload = dict(HOOK_INPUT, tool_input={"command": command, "n": [1, None, True]})
    proc = start_hook(home, payload, timeout="30")
    [req] = wait_for_reqs(home)

    assert json.loads(req.read_text())["tool_input"] == payload["tool_input"]

    hermes_answers(req, ALLOW)
    assert finish(proc)[0] == 0


def test_hook_ids_are_unique_and_answers_reach_the_right_hook(home):
    deny = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                   "decision": {"behavior": "deny", "message": "zweite"}}}
    first = start_hook(home, dict(HOOK_INPUT, tool_name="Bash"), timeout="30")
    second = start_hook(home, dict(HOOK_INPUT, tool_name="Write"), timeout="30")
    reqs = wait_for_reqs(home, count=2)

    assert len({r.stem for r in reqs}) == 2
    assert all(ID_CHARS.fullmatch(r.stem) for r in reqs)
    by_tool = {json.loads(r.read_text())["tool_name"]: r for r in reqs}
    hermes_answers(by_tool["Write"], deny)
    hermes_answers(by_tool["Bash"], ALLOW)

    assert json.loads(finish(first)[1]) == ALLOW
    assert json.loads(finish(second)[1]) == deny


def test_hook_times_out_silently(home):
    started = time.time()
    proc = start_hook(home, timeout="2")
    [req] = wait_for_reqs(home)  # the request was filed, nobody answers
    assert req.exists()

    rc, out, _err = finish(proc, seconds=10)
    elapsed = time.time() - started

    assert rc == 0
    assert out == ""  # no decision: the normal prompt takes over
    assert 1.5 <= elapsed < 8, "waited %.1fs for HCCS_HOOK_TIMEOUT=2" % elapsed
    assert not req.exists(), "a timed-out request must not stay in the spool"


def test_spool_cleaned_after_answer(home):
    proc = start_hook(home, timeout="30")
    [req] = wait_for_reqs(home)
    ans = req.with_suffix(".ans")

    hermes_answers(req, ALLOW)
    assert finish(proc)[0] == 0

    assert not req.exists()
    assert not ans.exists()
    assert list(spool(home).iterdir()) == []


# ---- install ---------------------------------------------------------------------------------

def test_install_puts_files_under_the_machine_home(home):
    path = permissions_mod().install(make_remote())

    assert permissions_mod().HOOK_DIR == "~/.local/state/hermes-claude-code-sessions"
    assert path == bash_path(hook_dir(home) / "hook-settings.json")
    assert (hook_dir(home) / "permission-hook.sh").is_file()
    assert (hook_dir(home) / "hook-settings.json").is_file()
    assert (hook_dir(home) / "VERSION").read_text().strip() == package_version()
    assert spool(home).is_dir()
    assert (hook_dir(home) / "permission-hook.sh").read_text() == HOOK.read_text()


def test_install_writes_absolute_script_path_into_settings(home):
    path = permissions_mod().install(make_remote())

    assert path == bash_path(hook_dir(home) / "hook-settings.json")   # the host's name of the file read here
    text = (hook_dir(home) / "hook-settings.json").read_text()
    assert "~" not in text
    script = bash_path(hook_dir(home) / "permission-hook.sh")
    settings = json.loads(text)
    [group] = settings["hooks"]["PermissionRequest"]
    [hook] = group["hooks"]
    assert hook["type"] == "command"
    assert script in hook["command"]
    assert hook["timeout"] == 630


def test_install_sends_content_over_stdin_not_the_command_line(home, tmp_path):
    permissions_mod().install(make_remote())

    log = ssh_log(tmp_path)
    assert log, "ssh was not called"
    body = [ln.strip() for ln in HOOK.read_text().splitlines() if len(ln.strip()) > 25]
    assert body, "the hook script has no line long enough to look for"
    for line in body:
        assert line not in log
    assert "PermissionRequest" not in log


def record_stdin_inputs(monkeypatch):
    """Capture every `input` the remote layer hands to subprocess.run."""
    inputs = []
    real = subprocess.run

    def spy(cmd, **kwargs):
        inputs.append(kwargs.get("input"))
        return real(cmd, **kwargs)

    monkeypatch.setattr(remote_mod().subprocess, "run", spy)
    return inputs


def test_install_writes_files_as_bytes_without_carriage_returns(home, monkeypatch):
    # Text-mode stdin turns "\n" into "\r\n" on Windows; the hook script would then fail in bash.
    inputs = record_stdin_inputs(monkeypatch)

    permissions_mod().install(make_remote())

    sent = [i for i in inputs if i is not None]
    assert sent, "install sent nothing over stdin"
    assert all(isinstance(i, bytes) for i in sent)
    assert all(b"\r" not in i for i in sent)
    assert HOOK.read_bytes() in sent


def test_answer_sends_body_as_bytes_without_carriage_returns(home, monkeypatch):
    put_req(home, "req-6", "2026-12-08T10:00:02Z")
    inputs = record_stdin_inputs(monkeypatch)

    permissions_mod().answer(make_remote(), "req-6", "deny", "n\u00f6 danke")

    sent = [i for i in inputs if i is not None]
    assert len(sent) == 1 and isinstance(sent[0], bytes)
    assert b"\r" not in sent[0] and sent[0].endswith(b"\n")


def test_install_is_idempotent(home):
    first = permissions_mod().install(make_remote())
    leftover = spool(home) / "keep.req"
    leftover.write_text("{}")
    before = {p.name: p.read_text() for p in hook_dir(home).iterdir() if p.is_file()}

    second = permissions_mod().install(make_remote())

    assert second == first
    assert {p.name: p.read_text() for p in hook_dir(home).iterdir() if p.is_file()} == before
    assert leftover.read_text() == "{}"


def test_installed_hook_script_runs(home):
    permissions_mod().install(make_remote())
    assert HOOK.is_file(), "missing %s" % HOOK
    env = dict(os.environ, HOME=str(home), HCCS_HOOK_TIMEOUT="30")
    proc = subprocess.Popen([*sh_words(), str(hook_dir(home) / "permission-hook.sh")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    proc.stdin.write(json.dumps(HOOK_INPUT))
    close_stdin(proc)
    [req] = wait_for_reqs(home)

    hermes_answers(req, ALLOW)

    assert json.loads(finish(proc)[1]) == ALLOW


# ---- pending ---------------------------------------------------------------------------------

def put_req(home, id, received_at, **over):
    body = dict(HOOK_INPUT, received_at=received_at, **over)
    spool(home).mkdir(parents=True, exist_ok=True)
    (spool(home) / (id + ".req")).write_text(json.dumps(body))


def test_pending_without_spool_is_empty(home):
    assert permissions_mod().pending(make_remote()) == []


def test_pending_lists_requests_with_fields(home):
    put_req(home, "b-2", "2026-12-08T10:00:02Z", tool_name="Write",
            tool_input={"file_path": "/x"}, permission_suggestions=[])
    put_req(home, "a-1", "2026-12-08T10:00:01Z")

    found = permissions_mod().pending(make_remote())

    assert [r.id for r in found] == ["a-1", "b-2"]
    first, second = found
    assert isinstance(first, permissions_mod().PermissionRequest)
    assert (first.session_id, first.cwd, first.tool_name) == (
        HOOK_INPUT["session_id"], HOOK_INPUT["cwd"], "Bash")
    assert first.tool_input == HOOK_INPUT["tool_input"]
    assert first.suggestions == HOOK_INPUT["permission_suggestions"]
    assert (second.tool_name, second.tool_input, second.suggestions) == (
        "Write", {"file_path": "/x"}, [])


def test_pending_tolerates_missing_suggestions(home):
    put_req(home, "c-3", "2026-12-08T10:00:03Z")
    body = json.loads((spool(home) / "c-3.req").read_text())
    del body["permission_suggestions"]
    (spool(home) / "c-3.req").write_text(json.dumps(body))

    [req] = permissions_mod().pending(make_remote())

    assert req.suggestions == []


def test_pending_skips_broken_and_foreign_files(home):
    put_req(home, "ok-1", "2026-12-08T10:00:01Z")
    (spool(home) / "half.req").write_text('{"session_id": "x", "tool_')
    (spool(home) / "ok-1.ans").write_text(json.dumps(ALLOW))
    (spool(home) / "new.req.tmp").write_text(json.dumps(HOOK_INPUT))
    (spool(home) / "notes.txt").write_text("hello")

    found = permissions_mod().pending(make_remote())

    assert [r.id for r in found] == ["ok-1"]


@pytest.mark.parametrize("banner_code", [
    "printf 'Welcome to box1\\n'",
    "printf 'Welcome to box1'",
], ids=["banner-line", "banner-without-newline"])
def test_pending_keeps_the_first_request_despite_login_banner(home, login_profile, banner_code):
    # k18: the login profile's stdout used to be glued to the first request's id, which was then lost.
    login_profile(banner_code)
    put_req(home, "a-1", "2026-12-08T10:00:01Z")
    put_req(home, "b-2", "2026-12-08T10:00:02Z", tool_name="Write")

    found = permissions_mod().pending(make_remote())

    assert [r.id for r in found] == ["a-1", "b-2"]
    assert [r.tool_name for r in found] == ["Bash", "Write"]


def test_pending_without_spool_is_empty_despite_login_banner(home, login_profile):
    login_profile("printf 'Welcome to box1\\n'")

    assert permissions_mod().pending(make_remote()) == []


def test_pending_ssh_failure_is_a_remote_error(home, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_MODE", "refused")

    with pytest.raises(remote_mod().RemoteError):
        permissions_mod().pending(make_remote())


# ---- answer ----------------------------------------------------------------------------------

def read_ans(home, id):
    return json.loads((spool(home) / (id + ".ans")).read_text())


def decision(body):
    assert body["hookSpecificOutput"]["hookEventName"] == "PermissionRequest"
    return body["hookSpecificOutput"]["decision"]


def test_answer_allow_writes_the_hook_json(home):
    put_req(home, "req-1", "2026-12-08T10:00:01Z")

    assert permissions_mod().answer(make_remote(), "req-1", "allow") is None

    assert read_ans(home, "req-1") == ALLOW


def test_answer_deny_carries_the_message(home):
    put_req(home, "req-2", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "req-2", "deny", "nicht ohne Review")

    assert decision(read_ans(home, "req-2")) == {"behavior": "deny", "message": "nicht ohne Review"}


def test_answer_deny_without_message_has_no_message_key(home):
    put_req(home, "req-3", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "req-3", "deny")

    assert decision(read_ans(home, "req-3")) == {"behavior": "deny"}


def test_answer_allow_ignores_the_message(home):
    put_req(home, "req-4", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "req-4", "allow", "bitte sehr")

    assert decision(read_ans(home, "req-4")) == {"behavior": "allow"}


# k55: ExitPlanMode's allow needs `updatedInput` (the whole tool input) or Claude Code ignores it.
PLAN_INPUT = {"plan": "# Plan\n- schritt \"eins\" `x` $(y)\n- ä ✓", "planFilePath": "/home/someone/.claude/plans/p.md"}


def test_answer_allow_with_updated_input_writes_it_into_the_decision(home):
    put_req(home, "req-u1", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "req-u1", "allow", updated_input=PLAN_INPUT)

    assert decision(read_ans(home, "req-u1")) == {"behavior": "allow", "updatedInput": PLAN_INPUT}


def test_answer_deny_ignores_updated_input(home):
    put_req(home, "req-u2", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "req-u2", "deny", "nein", updated_input=PLAN_INPUT)

    assert decision(read_ans(home, "req-u2")) == {"behavior": "deny", "message": "nein"}


def test_answer_allow_without_updated_input_is_unchanged(home):
    put_req(home, "req-u3", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "req-u3", "allow", updated_input=None)

    assert read_ans(home, "req-u3") == ALLOW


def test_answer_updated_input_roundtrip_with_the_hook_passes_it_unchanged(home):
    payload = dict(HOOK_INPUT, tool_name="ExitPlanMode", tool_input=PLAN_INPUT)
    proc = start_hook(home, payload, timeout="30")
    wait_for_reqs(home)
    [pending] = permissions_mod().pending(make_remote())
    assert pending.tool_input == PLAN_INPUT

    permissions_mod().answer(make_remote(), pending.id, "allow", updated_input=pending.tool_input)
    rc, out, _err = finish(proc)

    assert rc == 0
    assert decision(json.loads(out)) == {"behavior": "allow", "updatedInput": PLAN_INPUT}


def test_answer_sends_message_over_stdin_not_the_command_line(home, tmp_path):
    put_req(home, "req-5", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "req-5", "deny", "geheim-xyz-4711")

    assert "geheim-xyz-4711" in (spool(home) / "req-5.ans").read_text()
    assert "geheim-xyz-4711" not in ssh_log(tmp_path)


def test_answer_roundtrip_with_the_hook(home):
    proc = start_hook(home, timeout="30")
    [req] = wait_for_reqs(home)
    [pending] = permissions_mod().pending(make_remote())
    assert pending.id == req.stem

    permissions_mod().answer(make_remote(), pending.id, "deny", "nein danke")
    rc, out, _err = finish(proc)

    assert rc == 0
    assert decision(json.loads(out)) == {"behavior": "deny", "message": "nein danke"}
    assert permissions_mod().pending(make_remote()) == []


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "../x", "a b", "a;b", "a\nb",
                                 "$(x)", "x'y", "ä"])
def test_answer_rejects_malformed_id_before_ssh(home, tmp_path, bad):
    with pytest.raises(ValueError):
        permissions_mod().answer(make_remote(), bad, "allow")

    assert ssh_log(tmp_path) == ""


@pytest.mark.parametrize("bad", ["maybe", "ALLOW", "", "ask", None])
def test_answer_rejects_other_behavior_before_ssh(home, tmp_path, bad):
    with pytest.raises(ValueError):
        permissions_mod().answer(make_remote(), "req-1", bad)

    assert ssh_log(tmp_path) == ""


def test_answer_ssh_failure_is_a_remote_error(home, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_MODE", "auth")

    with pytest.raises(remote_mod().RemoteError):
        permissions_mod().answer(make_remote(), "req-1", "allow")


# ---- answer without an open request (decided by the coordinator, k11) -------------------------

def ssh_calls(tmp_path):
    return len(ssh_log(tmp_path).splitlines())


@pytest.mark.parametrize("behavior", ["allow", "deny"])
def test_answer_without_req_raises_and_leaves_no_ans(home, tmp_path, behavior):
    spool(home).mkdir(parents=True)

    with pytest.raises(Exception) as info:
        permissions_mod().answer(make_remote(), "gone-1", behavior, "x")

    assert not isinstance(info.value, (ValueError, remote_mod().RemoteError))
    assert "no open request gone-1" in str(info.value)
    assert list(spool(home).iterdir()) == []
    assert ssh_calls(tmp_path) == 1, "check and write must be one remote call"


def test_answer_without_spool_dir_raises_and_creates_nothing(home):
    with pytest.raises(Exception, match="no open request gone-2"):
        permissions_mod().answer(make_remote(), "gone-2", "allow")

    assert not (spool(home) / "gone-2.ans").exists()


def test_answer_with_req_is_one_remote_call(home, tmp_path):
    put_req(home, "live-1", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "live-1", "allow")

    assert ssh_calls(tmp_path) == 1


# ---- private files (review finding M4: tool_input can hold secrets) --------------------------

MODE_BITS = posix_only("Unix mode bits and umask: a Windows file has none to compare")


@pytest.fixture(params=[0o022, 0o002], ids=["umask022", "umask002"])
def loose_umask(request):
    """A permissive umask for hook, install and answer: nothing may depend on a strict default."""
    old = os.umask(request.param)
    yield request.param
    os.umask(old)


def mode(path):
    return path.stat().st_mode & 0o777


@MODE_BITS
def test_hook_spool_is_0700_and_req_is_0600(home, loose_umask):
    proc = start_hook(home, timeout="30")  # a fresh HOME: the hook makes the spool itself
    [req] = wait_for_reqs(home)

    assert oct(mode(spool(home))) == oct(0o700)
    assert oct(mode(req)) == oct(0o600)

    hermes_answers(req, ALLOW)
    assert finish(proc)[0] == 0


@MODE_BITS
def test_install_files_are_closed_to_group_and_others(home, loose_umask):
    permissions_mod().install(make_remote())

    assert oct(mode(spool(home))) == oct(0o700)
    assert oct(mode(hook_dir(home) / "hook-settings.json")) == oct(0o600)
    assert oct(mode(hook_dir(home) / "VERSION")) == oct(0o600)
    script = mode(hook_dir(home) / "permission-hook.sh")
    assert script in (0o600, 0o700), oct(script)


@MODE_BITS
def test_answer_writes_ans_with_0600(home, loose_umask):
    # No hook is running here, so the .ans stays and its mode can be read.
    permissions_mod().install(make_remote())
    put_req(home, "priv-1", "2026-12-08T10:00:01Z")

    permissions_mod().answer(make_remote(), "priv-1", "deny", "geheim")

    assert oct(mode(spool(home) / "priv-1.ans")) == oct(0o600)
    assert oct(mode(spool(home))) == oct(0o700)


# ---- spool hygiene (k19, rulings H1-H4 of the main agent) -------------------------------------
#
# H1: a spool file (*.req, *.ans, *.req.tmp) is stale when its mtime lies more than 11 minutes
# back, beyond the settings timeout of 630 s after which no hook waits for it any more.
# H2: pending removes stale files before listing, answer before it checks for <id>.req (a stale
# request then counts as not pending), install after writing; a failed removal aborts nothing.
# H3: the hook removes an existing <id>.ans before it files its request.
# H4: HCCS_HOOK_TIMEOUT counts only as a whole number 1 to 600 (at most three digits once leading
# zeros are stripped); anything else, oversized digit strings too, gives 600.
#
# Decisions of the test writer: "stale" is tested at 12 minutes and two days, "fresh" at 0 and 10
# minutes, clear of the 11-minute edge, where find implementations round differently. Files of
# other names stay, stale or not. The hook tests run under dash and bash.

STALE = 12 * 60
SPOOL_KINDS = (".req", ".ans", ".req.tmp")
ORPHAN = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                 "decision": {"behavior": "deny", "message": "verwaiste Antwort"}}}


def age(path, seconds):
    t = time.time() - seconds
    os.utime(path, (t, t))


def put_spool_file(home, name, seconds_old, text=None):
    spool(home).mkdir(parents=True, exist_ok=True)
    path = spool(home) / name
    path.write_text(json.dumps(dict(HOOK_INPUT, received_at="2026-12-08T10:00:00Z"))
                    if text is None else text)
    age(path, seconds_old)
    return path


def spool_names(home):
    return sorted(p.name for p in spool(home).iterdir())


def put_mixed_spool(home):
    """Stale and fresh files of every kind plus a stale foreign file; return the names to keep."""
    keep = ["notes.txt"]
    for kind in SPOOL_KINDS:
        put_spool_file(home, "old" + kind, STALE)
        put_spool_file(home, "ancient" + kind, 2 * 24 * 3600)
        put_spool_file(home, "new" + kind, 0)
        put_spool_file(home, "ten" + kind, 10 * 60)
        keep += ["new" + kind, "ten" + kind]
    put_spool_file(home, "notes.txt", STALE, text="not ours")
    return keep


def call_pending(home):
    permissions_mod().pending(make_remote())
    return []


def call_answer(home):
    put_req(home, "live-1", "2026-12-08T10:00:01Z")
    permissions_mod().answer(make_remote(), "live-1", "allow")
    return ["live-1.ans", "live-1.req"]


def call_install(home):
    permissions_mod().install(make_remote())
    return []


CALLERS = pytest.mark.parametrize("call", [call_pending, call_answer, call_install],
                                  ids=["pending", "answer", "install"])


@CALLERS
def test_stale_spool_files_are_removed_fresh_ones_stay(home, call):
    keep = put_mixed_spool(home)

    extra = call(home)

    assert spool_names(home) == sorted(keep + extra)


def test_pending_does_not_list_stale_requests(home):
    put_spool_file(home, "old-1.req", STALE)
    put_spool_file(home, "new-1.req", 0)

    found = permissions_mod().pending(make_remote())

    assert [r.id for r in found] == ["new-1"]


@pytest.mark.parametrize("behavior", ["allow", "deny"])
def test_answer_on_stale_request_raises_not_pending_and_writes_nothing(home, tmp_path, behavior):
    put_spool_file(home, "old-1.req", STALE)

    with pytest.raises(permissions_mod().NotPending, match="no open request old-1"):
        permissions_mod().answer(make_remote(), "old-1", behavior, "x")

    assert spool_names(home) == [], "the stale request is removed, no answer is written"
    assert ssh_calls(tmp_path) == 1, "cleanup, check and write stay one remote call"


@pytest.fixture
def unremovable_stale_file(home):
    """A stale .req in a read-only directory of the spool: removing it fails (unless root)."""
    locked = spool(home) / "locked"
    locked.mkdir(parents=True)
    put_spool_file(home, "locked/stuck.req", STALE)
    locked.chmod(0o500)
    yield locked
    locked.chmod(0o700)


@posix_only("the locked folder is a Unix mode (chmod 0o500) that stops the removal")
@CALLERS
def test_failed_cleanup_aborts_nothing(home, unremovable_stale_file, call):
    put_spool_file(home, "old.req", STALE)
    put_spool_file(home, "new.req", 0)

    extra = call(home)  # must not raise

    assert spool_names(home) == sorted(["locked", "new.req"] + extra)


# ---- the hook drops an orphan answer of its own id (H3) ---------------------------------------

_BY_SHELL = pytest.mark.parametrize("shell", ["dash", "bash"])
_SHELL_ONLY = posix_only("the hook runs under dash and bash on `exec`, the shell's pid and a fake `date` on a "
                         "colon-separated PATH; Git for Windows has neither dash nor those semantics")


def SHELLS(test):
    return _SHELL_ONLY(_BY_SHELL(test))


def shell_path(shell):
    path = shutil.which(shell)
    if path is None:
        pytest.skip("%s is not installed" % shell)
    return path


@SHELLS
def test_hook_removes_orphan_answer_of_its_id_before_filing(home, tmp_path, shell):
    # Couples to the id scheme "<UTC %Y%m%d%H%M%S>-<pid of the hook shell>": a gate holds the
    # wrapper until orphans for every id the hook can pick in the next seconds lie in the spool;
    # `exec` keeps the pid, so $$ in the hook is proc.pid.
    gate = tmp_path / "gate"
    argv = ["sh", "-c", 'while [ ! -e "$1" ]; do sleep 0.02; done; exec "$2" "$3"', "_",
            str(gate), shell_path(shell), str(HOOK)]
    proc = start_hook(home, timeout="30", argv=argv)
    now = time.time()
    predicted = {time.strftime("%Y%m%d%H%M%S", time.gmtime(now + s)) + "-%d" % proc.pid
                 for s in range(-1, 10)}
    for id in predicted:
        put_spool_file(home, id + ".ans", 0, text=json.dumps(ORPHAN))
    gate.touch()

    deadline = time.time() + 5
    reqs = []
    while time.time() < deadline and proc.poll() is None and not reqs:
        reqs = sorted(spool(home).glob("*.req"))
        time.sleep(0.02)
    if proc.poll() is not None:
        rc, out, err = finish(proc)
        raise AssertionError("the hook ended without waiting (rc %s), printing %r; stderr %r"
                             % (rc, out, err))
    assert len(reqs) == 1, "no .req within 5s"
    [req] = reqs
    assert req.stem in predicted, "the id scheme changed (%s); this test predicts it" % req.stem
    assert not req.with_suffix(".ans").exists()

    hermes_answers(req, ALLOW)
    rc, out, _err = finish(proc)

    assert rc == 0
    assert json.loads(out) == ALLOW


# ---- HCCS_HOOK_TIMEOUT is 1..600, otherwise 600 (H4) ------------------------------------------

class FakeClock:
    """`date +%s` for the hook, read from a file; every other `date` call goes to the real one.

    Couples to the hook measuring its wait with `date +%s`. Each `+%s` call is logged, so the test
    knows when the hook has looked at the clock.
    """

    T0 = 1_800_000_000

    def __init__(self, tmp_path):
        self.now = tmp_path / "clock"
        self.log = tmp_path / "clock.calls"
        bindir = tmp_path / "fakebin"
        bindir.mkdir()
        real = shutil.which("date")
        script = bindir / "date"
        script.write_text('#!/bin/sh\n'
                          'if [ "$1" = "+%%s" ] && [ -n "$FAKE_CLOCK" ]; then\n'
                          '  echo x >>"$FAKE_CLOCK_LOG"; cat "$FAKE_CLOCK"; exit 0\n'
                          'fi\n'
                          'exec %s "$@"\n' % real)
        script.chmod(0o755)
        self.env = {"PATH": "%s:%s" % (bindir, os.environ["PATH"]),
                    "FAKE_CLOCK": str(self.now), "FAKE_CLOCK_LOG": str(self.log)}
        self.set(0)

    def set(self, seconds):
        tmp = self.now.with_suffix(".tmp")
        tmp.write_text("%d\n" % (self.T0 + seconds))
        tmp.rename(self.now)

    def calls(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    def await_looks(self, proc, count, seconds=5):
        """Wait until the hook read the clock `count` more times, or ended."""
        target = self.calls() + count
        deadline = time.time() + seconds
        while time.time() < deadline and proc.poll() is None:
            if self.calls() >= target:
                return
            time.sleep(0.02)
        if proc.poll() is None:
            raise AssertionError("the hook did not read `date +%%s` within %ss" % seconds)


def assert_limit(home, tmp_path, shell, value, limit):
    """The hook waits at limit-1 s and has ended without output at limit+1 s."""
    clock = FakeClock(tmp_path)
    proc = start_hook(home, timeout=value, argv=[shell_path(shell), str(HOOK)], env=clock.env)
    try:
        wait_for_reqs(home)
        clock.await_looks(proc, 2)  # the start time is taken

        clock.set(limit - 1)
        clock.await_looks(proc, 2)  # one full check with the new time
        assert proc.poll() is None, (
            "HCCS_HOOK_TIMEOUT=%r: the hook ended at +%d s; the limit should be %d s"
            % (value, limit - 1, limit))

        clock.set(limit + 1)
        try:
            out, _err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            raise AssertionError("HCCS_HOOK_TIMEOUT=%r: the hook still waits at +%d s; the limit "
                                 "should be %d s" % (value, limit + 1, limit)) from None
        assert (proc.returncode, out) == (0, "")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


@SHELLS
@pytest.mark.parametrize("value", [
    "0", "000", "601", "0601", "999", "99999999999999999999", "abc", "12abc", "-5", "",
], ids=["zero", "zeros", "601", "0601", "999", "oversized", "abc", "12abc", "minus5", "empty"])
def test_hook_timeout_outside_1_to_600_gives_600(home, tmp_path, shell, value):
    assert_limit(home, tmp_path, shell, value, 600)


@SHELLS
@pytest.mark.parametrize("value,limit", [
    ("1", 1), ("5", 5), ("0005", 5), ("009", 9), ("599", 599),
], ids=["1", "5", "0005", "009", "599"])
def test_hook_timeout_in_range_is_honoured(home, tmp_path, shell, value, limit):
    assert_limit(home, tmp_path, shell, value, limit)

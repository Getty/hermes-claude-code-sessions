"""Live acceptance under Linux: following a foreign session (card k102, architecture 6.8).

Runs only with HCCS_LIVE=1 (make test-live), in the style of tests/live/test_acceptance.py, whose
header explains the set-up and is not repeated: the plugin's own registered handlers inside
`scoped_session_key`, the real watcher on the plugin's loop (`POLL_S` 1, `SESSIONS_S` 2, patched
constants), the real `claude` on this machine, "ssh" to it through tests/fake_ssh, a fake `ctx.llm`
and a `ctx.inject_message` that records what would wake the conversation. Everything lives under
.dev/. Here the fake model is a tripwire: any call to it fails the test, because nothing of a
followed session is ever judged.

Three sessions, all started BY HAND with `claude --bg` in the throwaway project (Haiku, tiny
prompts), never through the plugin's `start`:
  S  finishes after a short `sleep`, started without the plugin's hook.
  E  asks for a permission (`touch` is on the project's `permissions.ask`) and has no hook: it hangs
     at Claude Code's own prompt, and the spool holds nothing of it.
  F  started with the plugin's installed hook `--settings` file, like a session of "another
     Hermes": its request lands in the spool and waits for its starter.

Steps, each checked on the plugin's JSON answer or on what the conversation was woken with:
 a. claude_hosts add (without confirm: confirm_needed; with confirm: ok).
 b. S is listed by claude_sessions list with `tracking: foreign`.
 c. claude_sessions follow S -> ok, `tracking: followed`; list shows `followed`; following again -> ok,
    the note says it was followed already. (Following a session started through the plugin, `tracking:
    own`, would need a fourth session: not run live, unit tests cover it.)
 d. S finishes: one wake of KEY, its header says `followed` and `has finished`.
 e. E, blocked, followed: after two listings one wake with `claude attach <id>`, and no second one;
    nothing of E in the spool (it has no hook), no answer, no doubt event.
 f. F, followed: its request stays in the spool unanswered and unmarked (`watch_judged`), no doubt
    event, no decision, the fake model never called; no hang wake while the spool holds it;
    `claude_inbox answer` on its id is refused.
 g. claude_sessions unfollow E -> ok; E is still listed, stopped by the test afterwards, and no wake
    about it follows; unfollowing again -> `tracking: foreign`.
 h. Clean-up in `finally`: every session stopped and removed (`claude stop`, `claude rm`), the plugin
    unloaded, this run's spool files and the throwaway folders removed; then `claude agents --json`
    must list none of them.

Decisions of the test writer (not of the maintainer):
- Sessions by hand run `--permission-mode default --model haiku`; the project's own settings carry
  `permissions.ask: Bash(touch *)` (ask beats the user's allowlist) and `permissions.allow:
  Bash(sleep *)`, so S never asks. `.mcp.json` servers are disabled as in test_acceptance.py.
- The hook of F writes into the real $HOME's spool like the other live tests; F's request and
  everything else of this run go in `finally` (the files whose `cwd` is the project).
- Measurements go to .dev/follow-measure/ (git-ignored; real ids stay there) and are printed (-s).
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("HCCS_LIVE") != "1", reason="set HCCS_LIVE=1 to start real Claude Code sessions"),
]

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FAKE_SSH = HERE.parent / "fake_ssh"
MEASURE_DIR = ROOT / ".dev" / "follow-measure"

KEY = "agent:main:local:dm:follow1"   # neutral key of the calling conversation
ALIAS = "follow-box"                  # host alias; fake_ssh ignores it
SHORT_ID = re.compile(r"[0-9a-f]{8}")
BACKGROUNDED = re.compile(r"backgrounded\W+([0-9a-f]{8})")

SLEEP_S = 30
PROMPT_S = "Run exactly this shell command and nothing else: `sleep %d`. Then you are done." % SLEEP_S
PROMPT_E = "Run exactly this shell command and nothing else: `touch blockiert.txt`. Then you are done."
PROMPT_F = "Run exactly this shell command and nothing else: `touch fremd.txt`. Then you are done."

WAIT_LISTED_S = 60
WAIT_BLOCKED_S = 120
WAIT_WAKE_S = 40
WAIT_FINISH_S = 120
QUIET_S = 8   # several watcher passes (POLL_S 1, SESSIONS_S 2) in which nothing may happen


def poll(fn, seconds, every=1.0):
    deadline = time.time() + seconds
    while True:
        value = fn()
        if value or time.time() >= deadline:
            return value
        time.sleep(every)


class Store:
    def __init__(self):
        self.d = {}
        self.lock = threading.Lock()

    def get(self, key, default=None):
        with self.lock:
            return json.loads(json.dumps(self.d.get(key, default)))

    def set(self, key, value):
        with self.lock:
            self.d[key] = json.loads(json.dumps(value))


class TripwireLlm:
    """The judge of the plugin. A followed session's request is never judged, so any call is a failure
    of the plugin; the call is recorded and answers `doubt`."""

    def __init__(self):
        self.prompts = []

    def complete(self, messages, **_kw):
        self.prompts.append(messages[-1]["content"])
        return SimpleNamespace(text="doubt: not expected", provider="fake", model="fake", agent_id="default")


class FakeCtx:
    plugin_id = "claude-code-sessions"

    def __init__(self):
        self.settings = {}
        self.state = Store()
        self.llm = TripwireLlm()
        self.unload_callbacks = []
        self.injected = []
        self.tools = {}
        self.hooks = {}
        self.commands = {}
        self.skills = []

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def on_unload(self, callback):
        self.unload_callbacks.append(callback)

    def register_auxiliary_task(self, key, *, display_name, description, defaults=None, inherit_from=None):
        pass

    def register_skill(self, name, path, description="", frontmatter=None):
        self.skills.append(name)

    def register_hook(self, name, callback):
        self.hooks.setdefault(name, []).append(callback)

    def register_command(self, name, handler, description="", args_hint="", argument_mode=None, busy_policy=None):
        self.commands[name] = handler

    def register_tool(self, name, toolset, schema, handler, *, is_async=False, description="", **_kw):
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler, "is_async": is_async}

    def inject_message(self, content, role="user", *, session_key=None, origin=None):
        self.injected.append({"content": content, "role": role, "session_key": session_key, "at": time.time()})
        return True

    def unload(self):
        for callback in self.unload_callbacks:
            callback()
        self.unload_callbacks = []


def agents(remote):
    from claude_code_sessions import sessions

    return {info.id: info for info in sessions.list_sessions(remote)}


def mcpjson_servers(folder):
    names = set()
    for d in (folder, *folder.parents):
        try:
            servers = json.loads((d / ".mcp.json").read_text(encoding="utf-8")).get("mcpServers") or {}
        except (OSError, ValueError, AttributeError):
            continue
        names.update(servers if isinstance(servers, dict) else [])
    return sorted(names)


# --- the scenario ------------------------------------------------------------------------------


def test_follow_a_foreign_session_linux(monkeypatch, capsys):
    from claude_code_sessions import permissions, sessions, watcher
    from claude_code_sessions.remote import Remote

    claude = shutil.which("claude")
    if not claude:
        pytest.fail("HCCS_LIVE=1 but no claude on PATH")

    run_id = uuid.uuid4().hex[:6]
    project = ROOT / ".dev" / ("follow-" + run_id)
    aux = ROOT / ".dev" / ("follow-%s-aux" % run_id)
    home = aux / "hermes-home"
    shim = aux / "bin"
    ssh_log = aux / "ssh.log"
    for d in (project / ".claude", home, shim):
        d.mkdir(parents=True)
    (project / "CLAUDE.md").write_text("# Follow project\n\nThrowaway folder of the hermes-claude-code-sessions "
                                       "follow check; it is removed after the run.\n", encoding="utf-8")
    (project / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"ask": ["Bash(touch *)"], "allow": ["Bash(sleep *)"]}}, indent=2) + "\n",
        encoding="utf-8")
    (project / ".claude" / "settings.local.json").write_text(
        json.dumps({"disabledMcpjsonServers": mcpjson_servers(project)}, indent=2) + "\n", encoding="utf-8")
    (shim / "ssh").symlink_to(FAKE_SSH)
    monkeypatch.setenv("PATH", "%s%s%s" % (shim, os.pathsep, os.environ.get("PATH", "")))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("FAKE_SSH_LOG", str(ssh_log))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.setattr(watcher, "POLL_S", 1)
    monkeypatch.setattr(watcher, "SESSIONS_S", 2)

    remote = Remote(host=ALIAS)
    hook_dir = Path(os.path.expanduser(permissions.HOOK_DIR))
    hook_dir_existed = hook_dir.exists()
    hook_settings = hook_dir / "hook-settings.json"

    started = []          # short ids of every session this run started, by hand
    measure = {"run": run_id, "claude_version": None, "steps": {}, "cleanup": {}}
    t0 = time.monotonic()

    def step(name, value=None):
        measure["steps"][name] = {"t_s": round(time.monotonic() - t0, 1), **(value or {})}

    def by_hand(name, prompt, hook=False):
        """`claude --bg` in the project, as a person would type it; the plugin is not involved."""
        argv = [claude, "--bg", "-n", name, "--model", "haiku", "--permission-mode", "default",
                *(["--settings", str(hook_settings)] if hook else []), "--", prompt]
        done = subprocess.run(argv, cwd=project, capture_output=True, text=True, timeout=120)
        text = done.stdout + done.stderr
        found = BACKGROUNDED.search(text)
        if found:
            started.append(found.group(1))
        if "Workspace not trusted" in text:
            pytest.fail("the project folder is not trusted; open %s once with `claude`. %s" % (ROOT, text))
        assert done.returncode == 0 and found, "claude --bg failed: %s" % text
        return found.group(1)

    ctx = FakeCtx()
    failure = None
    try:
        from claude_code_sessions import register
        from gateway.session_context import scoped_session_key

        measure["claude_version"] = os.popen("claude --version").read().strip()
        register(ctx)

        def call(tool, **args):
            if args.get("confirm") is True:
                [gate] = ctx.hooks["pre_tool_call"]
                verdict = gate(tool_name=tool, args=dict(args), session_id="follow-session",
                               tool_call_id="call_follow", task_id="follow")
                assert verdict is None or verdict["action"] == "approve", "the gate blocked %s: %s" % (args, verdict)
            with scoped_session_key(KEY):
                text = ctx.tools[tool]["handler"](args, task_id="follow", session_id="follow-session")
            assert isinstance(text, str), "handler returned %r, not JSON text" % (text,)
            return json.loads(text)

        def listed(short_id):
            rows = call("claude_sessions", action="list", host=ALIAS)["hosts"][0]["sessions"]
            return next((r for r in rows if r["id"] == short_id), None)

        def wakes_about(short_id, since=0):
            return [m for m in ctx.injected[since:] if short_id in m["content"]]

        def spool_request(info):
            return next((r for r in permissions.pending(remote) if r.session_id == info.session_id), None)

        # a. take up the host
        out = call("claude_hosts", action="add", host=ALIAS, project=project.name)
        assert out["status"] == "confirm_needed", out
        out = call("claude_hosts", action="add", host=ALIAS, confirm=True, project=project.name)
        assert out["status"] == "ok" and "claude" in out["host"]["commands"], out
        assert hook_settings.exists(), "add installed no hook"
        step("a_add", {"status": out["status"]})

        # b. a session nobody asked the plugin to start
        s = by_hand("hand-s-" + run_id, PROMPT_S)
        info = poll(lambda: agents(remote).get(s), WAIT_LISTED_S)
        assert info is not None, "S %s is not listed" % s
        row = listed(s)
        assert row is not None and row["tracking"] == "foreign", row
        step("b_foreign", {"tracking": row["tracking"]})

        # c. follow it, twice
        out = call("claude_sessions", action="follow", host=ALIAS, session=s)
        assert out["status"] == "ok" and out["tracking"] == "followed" and out["id"] == s, out
        assert listed(s)["tracking"] == "followed"
        again = call("claude_sessions", action="follow", host=ALIAS, session=s)
        assert again["status"] == "ok" and again["tracking"] == "followed", again
        assert "Was already followed" in again["note"], again
        step("c_follow", {"first": out["tracking"], "again_note": again["note"][:40]})

        # e + f need their sessions now, so that S is still sleeping while they are checked
        e = by_hand("hand-e-" + run_id, PROMPT_E)
        f = by_hand("hand-f-" + run_id, PROMPT_F, hook=True)

        def blocked(short_id):
            got = agents(remote).get(short_id)
            return got if got is not None and got.state == "blocked" and got.session_id else None

        e_info = poll(lambda: blocked(e), WAIT_BLOCKED_S)
        assert e_info is not None, "E never blocked: %r" % agents(remote).get(e)
        assert e_info.waiting_for == "permission prompt", e_info
        assert spool_request(e_info) is None, "E has no hook, the spool must hold nothing of it"

        # e. a hang of a followed session without any hook
        out = call("claude_sessions", action="follow", host=ALIAS, session=e)
        assert out["status"] == "ok" and out["tracking"] == "followed", out
        hang = poll(lambda: wakes_about(e), WAIT_WAKE_S)
        assert hang, "no wake about the hanging E: %r" % ctx.injected
        time.sleep(QUIET_S)
        hang = wakes_about(e)
        assert len(hang) == 1, "the hang must be reported exactly once: %r" % hang
        [wake] = hang
        assert wake["session_key"] == KEY
        assert "followed" in wake["content"] and "claude attach %s" % e in wake["content"], wake
        assert spool_request(e_info) is None
        step("e_hang", {"wakes": 1, "first_line": wake["content"].split("\n", 1)[0].replace(e, "<id>")})

        # f. a request whose starter is another Hermes stays where it is
        f_info = poll(lambda: blocked(f), WAIT_BLOCKED_S)
        assert f_info is not None, "F never blocked: %r" % agents(remote).get(f)
        request = poll(lambda: spool_request(f_info), WAIT_BLOCKED_S)
        assert request is not None and request.tool_name == "Bash", "F's request is not in the spool"
        out = call("claude_sessions", action="follow", host=ALIAS, session=f)
        assert out["status"] == "ok" and out["tracking"] == "followed", out
        time.sleep(QUIET_S)
        still = spool_request(f_info)
        assert still is not None and still.id == request.id, "the request of F was taken from the spool"
        assert not list((hook_dir / "spool").glob(request.id + ".ans")), "an answer was written for F"
        judged = ctx.state.get("watch_judged") or {}
        assert request.id not in [i for ids in judged.values() for i in ids], judged
        assert not ctx.state.get("judge_decisions"), ctx.state.get("judge_decisions")
        assert ctx.llm.prompts == [], "the model was asked about a followed session: %r" % ctx.llm.prompts
        assert not [ev for ev in (ctx.state.get("inbox_events") or []) if ev.get("kind") == "doubt"]
        assert not wakes_about(f), "F was reported although its starter's hook still holds the request: %r" % wakes_about(f)
        refused = call("claude_inbox", action="answer", id=request.id, decision="allow",
                       basis="user_said", user_words="allow it")
        assert refused["status"] != "ok", refused
        assert spool_request(f_info) is not None and not list((hook_dir / "spool").glob(request.id + ".ans"))
        step("f_request_stays", {"answer_status": refused["status"]})

        # d. the followed session finishes
        def finish_wakes():
            return [m for m in wakes_about(s) if "has finished" in m["content"]]

        done = poll(finish_wakes, WAIT_FINISH_S, every=2)
        assert done, "no finish wake for S: %r; %r" % (agents(remote).get(s), ctx.injected)
        time.sleep(QUIET_S / 2)
        done = finish_wakes()
        assert len(done) == 1 and done[0]["session_key"] == KEY, done
        assert "followed" in done[0]["content"], done[0]
        assert done[0]["content"].startswith("[claude-code-sessions]")
        step("d_finished", {"first_line": done[0]["content"].split("\n", 1)[0].replace(s, "<id>")})
        assert ctx.llm.prompts == [] and not ctx.state.get("judge_decisions")

        # g. let E go; it is not stopped by that
        mark = len(ctx.injected)
        out = call("claude_sessions", action="unfollow", host=ALIAS, session=e)
        assert out["status"] == "ok" and out["tracking"] == "foreign", out   # the relation after the call
        assert agents(remote).get(e) is not None and agents(remote)[e].state == "blocked", "unfollow touched E"
        assert listed(e)["tracking"] == "foreign"
        sessions.stop(remote, e)   # the watcher of this host keeps running for F, so it would see E end
        time.sleep(QUIET_S)
        assert wakes_about(e, mark) == [], wakes_about(e, mark)
        out = call("claude_sessions", action="unfollow", host=ALIAS, session=e)
        assert out["status"] == "ok" and out["tracking"] == "foreign", out
        step("g_unfollow", {"wakes_after": 0})

        measure["injected_total"] = len(ctx.injected)
        measure["llm_prompts_total"] = len(ctx.llm.prompts)
    except BaseException as exc:
        failure = exc
        raise
    finally:
        leftovers = []
        for short_id in started:
            for verb in (sessions.stop, sessions.remove):
                try:
                    verb(remote, short_id)
                except Exception as exc:
                    if verb is sessions.remove and "No session matching" not in str(exc):
                        leftovers.append("claude rm %s failed: %s" % (short_id, exc))
        try:
            ctx.unload()
        except Exception as exc:
            leftovers.append("unload failed: %r" % exc)
        try:
            listing = agents(remote)
        except Exception as exc:
            listing = {}
            leftovers.append("claude agents --json failed: %r" % exc)
        still_listed = sorted(set(started) & set(listing))
        if still_listed:
            leftovers.append("sessions still listed: %s" % still_listed)
        loop_threads = [t.name for t in threading.enumerate() if t.name == "claude_code_sessions-loop" and t.is_alive()]
        if loop_threads:
            leftovers.append("plugin loop thread still alive")
        if not hook_dir_existed:
            shutil.rmtree(hook_dir, ignore_errors=True)
        else:
            for req in (hook_dir / "spool").glob("*.req"):
                try:
                    cwd = json.loads(req.read_text(encoding="utf-8")).get("cwd", "")
                except (OSError, ValueError):
                    continue
                if os.path.realpath(cwd) == os.path.realpath(project):
                    leftovers.append("spool request left: %s" % req.name)
                    req.unlink(missing_ok=True)
                    req.with_suffix(".ans").unlink(missing_ok=True)
        shutil.rmtree(project, ignore_errors=True)
        shutil.rmtree(aux, ignore_errors=True)
        measure["cleanup"] = {"started": len(started), "listed_after": len(still_listed),
                              "loop_thread_alive": bool(loop_threads),
                              "hook_dir_removed": not hook_dir_existed and not hook_dir.exists(),
                              "throwaway_removed": not project.exists() and not aux.exists()}
        measure["duration_s"] = round(time.monotonic() - t0, 1)
        measure["failed"] = None if failure is None else "%s: %s" % (type(failure).__name__, str(failure)[:300])
        MEASURE_DIR.mkdir(parents=True, exist_ok=True)
        (MEASURE_DIR / ("%s-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), run_id))).write_text(
            json.dumps(measure, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        with capsys.disabled():
            print("\nfollow measurements: " + json.dumps(measure, ensure_ascii=False, default=str))
            if leftovers:
                print("follow leftovers: %s" % leftovers)
        if leftovers and failure is None:
            raise AssertionError("clean-up incomplete: %s" % leftovers)

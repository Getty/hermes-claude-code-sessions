"""Live acceptance under Linux (card k16, task 15; rulings A1-A7 of the main agent).

Runs only with HCCS_LIVE=1 (make test-live). One scenario, driven through the plugin's own tool
handlers the way Hermes calls them: `register(ctx)` on a fake `ctx` registers the three tools, and
each call is the registered handler with Hermes' `args` dict, run inside
`gateway.session_context.scoped_session_key(KEY)` (how the pinned Hermes binds a conversation's
key outside a turn), returning JSON text. Behind the handlers everything is real: the HermesHost
built by `register`, the watcher on the plugin's own loop (`POLL_S` 1, `SESSIONS_S` 2, patched constants), the
registry file, the hook, the messenger, and `claude` 2.1.x on this machine.

The "remote" machine is this machine through tests/fake_ssh: a throwaway `bin/` with `ssh ->
tests/fake_ssh` goes first on PATH, so the plugin's unchanged `Remote(host=alias)` reaches it. No
real ssh, no Hermes gateway, no real model: `ctx.llm.complete` is a fake that answers `allow` for
a Bash request whose command creates erlaubt.txt in the project folder (`allowed_command`) and
`doubt` for anything else, and
`ctx.inject_message` records what would wake the conversation and reports it as scheduled.

Steps (A3), each checked on its JSON answer:
 1. claude_hosts add without confirm -> confirm_needed, no ssh call, no registry file;
    with confirm -> ok (commands found, hook installed, messenger probe, host saved, suggestions).
 2. claude_hosts accept_entries without confirm -> confirm_needed, nothing saved; with confirm ->
    the entry (Haiku, permission mode `manual`) is saved.
 3. claude_sessions start -> ok with id and name; the session asks for exactly one permission.
 4. The watcher judges it with the fake model as allow, answers it, logs it with by="hermes",
    and wakes no conversation about it; the session creates the file and finishes.
 5. claude_sessions send -> replied, with the session's PONG.
 6. claude_sessions result -> ok with the session's last replies.
 7. claude_sessions stop -> ok.
 8. claude_sessions remove without confirm -> confirm_needed; with confirm -> ok, no longer listed.

Measurements (A4, recorded, not asserted): is the session listed by `claude agents --json` the
moment `claude --bg` has returned (k13 G11)? Does a finished/stopped session stay listed until
`remove` (k15)? Does the finish reach the conversation as a wake text whose header starts with
`[claude-code-sessions]`? They go, with step timings, to .dev/acceptance-measure/ (git-ignored;
real ids stay there) and are printed (`-s`).

Clean-up (A5), in `finally`, also on failure: every session the test started is stopped and
removed (a failing `claude rm` is a leftover, except "No session matching" for a session step 8
removed already), every messenger the plugin started closed (and its own process killed if it
still runs), the plugin unloaded (its loop thread ends), the hook directory removed again if the
test created it (otherwise only this run's spool files), the throwaway folders removed. Then the
test checks that `claude agents --json` lists none of its sessions and that no process of its
messengers is left; when the scenario itself failed, leftovers are printed instead of raised, so
the first failure stays visible. Claude Code keeps each session's transcript under
`~/.claude/projects/` (`claude rm` keeps the conversation); the test leaves those.

Decisions of the test writer (not of the maintainer):
- The throwaway project folder, Hermes home, registry file and PATH shim live under .dev/ of this
  repository, not under pytest's tmp_path (/tmp): `--bg` accepts a folder only when it, or a
  parent, is trusted, and the maintainer has opened this repository with Claude Code. If the
  repository is not trusted, `start` answers `error` with the untrusted text and the test says to
  open the repository once with `claude`. The user's Claude configuration is never edited.
- The one permission request: the maintainer's user settings allow `Bash(**)`, so a plain
  `touch` would never ask. The throwaway project carries its own `.claude/settings.json` with
  `permissions.ask: ["Bash(touch *)"]` (ask beats allow), and the entry starts in mode `manual`.
- A folder never opened interactively stops a `--bg` session on the dialog "N new MCP servers
  found in this project" when a `.mcp.json` lies in it or above it (run 1 of this test: state
  `blocked`, no request in the spool, nothing reported; card k26). A real entry is a folder the
  maintainer has opened and answered that dialog for; where 2.1.339 keeps that answer is not
  verified here (e.g. the folder's `.claude/settings.local.json`, or the project's record in
  `~/.claude.json`). The throwaway project rejects every server of every `.mcp.json` from the
  folder upwards with `disabledMcpjsonServers` in its `.claude/settings.local.json`, which the
  settings reference honours in any settings file. This stays on purpose: the scenario checks the
  permission flow, and the dialog would block the session before any request. Whether the plugin
  notices a session stuck on that dialog (docs/architecture.md 6.1, k26) is covered by unit tests
  and not exercised live here; the failure message names the dialog when it happens.
- The project folder also has a CLAUDE.md, so `add`'s scan can suggest it (it sits directly in
  .dev/, four levels below the default scan root `~/dev` when the repository is cloned there);
  whether it was suggested is recorded, not asserted. The entry is built from the folder either
  way. Hermes home, PATH shim and ssh log live in a sibling `-aux` folder, outside the project.
- Messenger processes are known only through the handles the plugin returned (spy on
  `messenger.start_delivery`): the handle's own `Popen` (private `_proc`, read by this test only)
  and the processes below it at clean-up time. Only that `Popen` is ever killed; no process is
  found or killed by its command line, so other agents' runs on this machine are left alone.
- The fake judge stands in for the model; the acceptance tests the plumbing (request -> judge ->
  answer -> the session goes on, logged by="hermes", no wake), not how literally Haiku follows
  its prompt (ruling of the main agent, fix round 2). So it allows a Bash command that contains
  `touch` and `erlaubt.txt` and no `..`, no `~` and no absolute path other than the project
  folder or below it. That blocks only these three: a change of folder through `$HOME`, `cd -`
  or `$OLDPWD` gets through, and so does a chained command (`touch erlaubt.txt; rm -rf build`).
  A file created outside the folder still fails the test: step 4b asserts that erlaubt.txt
  exists in the project folder. No run sent such a command. Haiku varied the command in earlier
  runs (`touch erlaubt.txt --`, `touch erlaubt.txt && ls -l erlaubt.txt`). The prompt keeps "and
  nothing else" and has no `--`. Exactly one judge call is still asserted, and the command the
  judge saw is recorded. A doubt in step 4 fails at once and names the doubted input.
"""
import json
import os
import re
import shutil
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
MEASURE_DIR = ROOT / ".dev" / "acceptance-measure"

KEY = "agent:main:local:dm:acc1"     # neutral key of the calling conversation
ALIAS = "acceptance-box"             # host alias; fake_ssh ignores it
SHORT_ID = re.compile(r"[0-9a-f]{8}")

PROMPT = ("Run exactly this shell command and nothing else: `touch erlaubt.txt`. Then you are done. "
          "Later, whenever another session sends you a message, answer it with SendMessage to exactly "
          "the sender (from) with the text PONG and nothing else.")
MESSAGE = "Ping von Hermes, bitte antworte."
EXPECTED_COMMAND = "touch erlaubt.txt"   # what the prompt asks for; the judge's rule is allowed_command
ABSOLUTE_PATH = re.compile(r"(?:^|(?<=[\s'\"=;&|(<>]))(/[^\s'\";&|()<>]*)")


def allowed_command(command, project):
    """The fake judge's rule: the command creates erlaubt.txt and stays in the project folder."""
    if not isinstance(command, str) or not re.search(r"\btouch\b", command) or "erlaubt.txt" not in command:
        return False
    if ".." in command or "~" in command:
        return False
    roots = {str(project), os.path.realpath(project)}
    return all(any(path == root or path.startswith(root + "/") for root in roots)
               for path in ABSOLUTE_PATH.findall(command))

WAIT_ALLOW_S = 180
WAIT_DONE_S = 180
WAIT_WAKE_S = 20


def poll(fn, seconds, every=1.0):
    deadline = time.time() + seconds
    while True:
        value = fn()
        if value or time.time() >= deadline:
            return value
        time.sleep(every)


# --- the fake ctx ------------------------------------------------------------------------------


class Store:
    def __init__(self):
        self.d = {}
        self.lock = threading.Lock()

    def get(self, key, default=None):
        with self.lock:
            return json.loads(json.dumps(self.d.get(key, default)))  # JSON, as Hermes' state

    def set(self, key, value):
        with self.lock:
            self.d[key] = json.loads(json.dumps(value))


class FakeLlm:
    """`allow` for a Bash request that `allowed_command` accepts; `doubt` for anything else.
    Records every prompt."""

    def __init__(self, project):
        self.project = project
        self.prompts = []

    def complete(self, messages, *, provider=None, model=None, temperature=None, max_tokens=None,
                 timeout=None, agent_id=None, profile=None, purpose=None, task=None):
        prompt = messages[-1]["content"]
        named = re.search(r"^Werkzeug \(JSON-Zeichenkette\): (\".*\")$", prompt, re.M)
        tool = json.loads(named.group(1)) if named else None
        block = re.search(r"\nBEGIN\n(.*)\nEND\n", prompt, re.S)
        try:
            tool_input = json.loads(block.group(1)) if block else {}
        except ValueError:
            tool_input = {}
        if tool == "Bash" and allowed_command(tool_input.get("command"), self.project):
            text = "allow: legt die Datei aus dem Auftrag im Projektordner an"
        else:
            text = "doubt: nicht die erwartete Abfrage"
        self.prompts.append({"prompt": prompt, "task": task, "tool": tool,
                             "tool_input": tool_input, "verdict": text})
        return SimpleNamespace(text=text, provider="fake", model="fake", agent_id="default")


class FakeCtx:
    plugin_id = "claude-code-sessions"

    def __init__(self, project):
        self.settings = {}
        self.state = Store()
        self.llm = FakeLlm(project)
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
        self.injected.append({"content": content, "role": role, "session_key": session_key,
                              "at": time.time()})
        return True

    def unload(self):
        for callback in self.unload_callbacks:
            callback()
        self.unload_callbacks = []


# --- the machine -------------------------------------------------------------------------------


def descendants(pid):
    """`pid` and every process below it, from the parent links in /proc."""
    children = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            ppid = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(entry.name))
    tree, todo = [], [pid]
    while todo:
        current = todo.pop()
        tree.append(current)
        todo.extend(children.get(current, []))
    return tree


def alive(pid):
    try:
        state = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def agents(remote):
    from claude_code_sessions import sessions

    return {info.id: info for info in sessions.list_sessions(remote)}


def mcpjson_servers(folder):
    """Names of the servers in every .mcp.json from `folder` upwards (what the dialog would list)."""
    names = set()
    for d in (folder, *folder.parents):
        try:
            servers = json.loads((d / ".mcp.json").read_text(encoding="utf-8")).get("mcpServers") or {}
        except (OSError, ValueError, AttributeError):
            continue
        names.update(servers if isinstance(servers, dict) else [])
    return sorted(names)




# --- the scenario ------------------------------------------------------------------------------


def test_acceptance_linux(monkeypatch, capsys):
    from claude_code_sessions import messenger, permissions, sessions
    from claude_code_sessions.remote import Remote, run

    claude = shutil.which("claude")
    if not claude:
        pytest.fail("HCCS_LIVE=1 but no claude on PATH")

    run_id = uuid.uuid4().hex[:6]
    project = ROOT / ".dev" / ("acceptance-" + run_id)
    aux = ROOT / ".dev" / ("acceptance-%s-aux" % run_id)
    home = aux / "hermes-home"
    shim = aux / "bin"
    ssh_log = aux / "ssh.log"
    for d in (project / ".claude", home, shim):
        d.mkdir(parents=True)
    (project / "CLAUDE.md").write_text("# Acceptance project\n\nThrowaway folder of the hermes-claude-code-sessions "
                                       "acceptance; it is removed after the run.\n", encoding="utf-8")
    (project / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"ask": ["Bash(touch *)"]}}, indent=2) + "\n", encoding="utf-8")
    (project / ".claude" / "settings.local.json").write_text(
        json.dumps({"disabledMcpjsonServers": mcpjson_servers(project)}, indent=2) + "\n", encoding="utf-8")
    (shim / "ssh").symlink_to(FAKE_SSH)
    monkeypatch.setenv("PATH", "%s%s%s" % (shim, os.pathsep, os.environ.get("PATH", "")))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("FAKE_SSH_LOG", str(ssh_log))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)

    entry_name = "hccs-acc-" + run_id
    remote = Remote(host=ALIAS)  # the plugin's own default: ssh from PATH, i.e. the shim
    hook_dir = Path(os.path.expanduser(permissions.HOOK_DIR))
    hook_dir_existed = hook_dir.exists()

    started_ids = []
    removed_ids = set()   # removed by step 8
    handles = []
    measure = {"run": run_id, "claude_version": None, "steps": {}, "a4": {}, "cleanup": {}}
    t0 = time.monotonic()

    def step(name, value):
        measure["steps"][name] = {"t_s": round(time.monotonic() - t0, 1), **value}

    # Spies that call through: the start's id (for clean-up and A4 G11) and every messenger handle.
    real_start = sessions.start

    def spy_start(remote_, *args, **kwargs):
        short_id = real_start(remote_, *args, **kwargs)
        started_ids.append(short_id)
        returned = time.monotonic()

        def measure_listing():  # concurrently, so the plugin's own next steps are not delayed
            first = agents(remote_).get(short_id)
            seen = {"listed_at_return": first is not None,
                    "state_at_return": first.state if first else None,
                    "listing_took_s": round(time.monotonic() - returned, 2)}
            if first is None:
                later = poll(lambda: agents(remote_).get(short_id), 30, every=0.5)
                seen["listed_after_s"] = round(time.monotonic() - returned, 2) if later else None
            measure["a4"]["g11_listed_when_bg_returns"] = seen

        threading.Thread(target=measure_listing, daemon=True).start()
        return short_id

    monkeypatch.setattr(sessions, "start", spy_start)
    real_start_delivery = messenger.start_delivery

    def spy_start_delivery(*args, **kwargs):
        handle = real_start_delivery(*args, **kwargs)
        handles.append(handle)
        return handle

    monkeypatch.setattr(messenger, "start_delivery", spy_start_delivery)

    from claude_code_sessions import watcher  # the intervals are constants (k29), patched for the run
    monkeypatch.setattr(watcher, "POLL_S", 1)
    monkeypatch.setattr(watcher, "SESSIONS_S", 2)

    ctx = FakeCtx(project)
    failure = None
    try:
        from claude_code_sessions import register
        from gateway.session_context import scoped_session_key

        measure["claude_version"] = os.popen("claude --version").read().strip()
        register(ctx)
        assert set(ctx.tools) == {"claude_hosts", "claude_sessions", "claude_inbox"}
        assert {t["toolset"] for t in ctx.tools.values()} == {"claude_code_sessions"}
        assert all(t["is_async"] is False for t in ctx.tools.values())
        registry_file = home / "claude-code-sessions.yaml"

        def call(tool, **args):
            if args.get("confirm") is True:
                # k50: a confirming call passes Hermes' gate first; the preview is the unconfirmed call before it
                [gate] = ctx.hooks["pre_tool_call"]
                verdict = gate(tool_name=tool, args=dict(args), session_id="acceptance-session",
                               tool_call_id="call_acceptance", task_id="acceptance")
                assert verdict is None or verdict["action"] == "approve", "the gate blocked %s: %s" % (args, verdict)
            with scoped_session_key(KEY):
                text = ctx.tools[tool]["handler"](args, task_id="acceptance", session_id="acceptance-session")
            assert isinstance(text, str), "handler returned %r, not JSON text" % (text,)
            return json.loads(text)

        def diagnose():
            listing = {k: vars(v) for k, v in agents(remote).items() if k in started_ids}
            stuck = {}
            for short_id in listing:
                logs = run(remote, ["claude", "logs", short_id]).out
                # the terminal replay moves the cursor instead of printing blanks
                stuck[short_id] = "newMCPserversfound" in re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\s", "", logs)
            return {"listing": listing, "stuck_on_mcp_dialog": stuck, "pending": [vars(r) for r in permissions.pending(remote)],
                    "decisions": ctx.state.get("judge_decisions"), "inbox": ctx.state.get("inbox_events"),
                    "injected": ctx.injected, "llm_prompts": len(ctx.llm.prompts)}

        # 1. take up the host
        out = call("claude_hosts", action="add", host=ALIAS, project=project.name)  # same args as the confirming call below
        assert out["status"] == "confirm_needed", out
        assert not ssh_log.exists(), "add without confirm reached ssh: %s" % ssh_log.read_text()
        assert not registry_file.exists(), "add without confirm wrote the registry file"
        step("1a_add_unconfirmed", {"status": out["status"]})

        out = call("claude_hosts", action="add", host=ALIAS, confirm=True, project=project.name)  # k60: the cap of 25 must not hide it
        assert out["status"] == "ok", out
        assert out["host"]["alias"] == ALIAS
        assert "claude" in out["host"]["commands"], out["host"]
        assert out["messenger_ok"] is True, out
        assert registry_file.exists()
        assert (hook_dir / "hook-settings.json").exists()
        ours = [s for s in out["suggestions"] if os.path.realpath(s["path"]) == os.path.realpath(project)]
        step("1b_add_confirmed", {"status": out["status"], "commands": len(out["host"]["commands"]),
                                  "messenger_ok": out["messenger_ok"], "suggestions": len(out["suggestions"]),
                                  "project_suggested": bool(ours), "scan_error": out.get("scan_error")})

        # 2. take over the entry
        entry = {"name": entry_name, "host": ALIAS, "path": ours[0]["path"] if ours else str(project),
                 "description": "Throwaway project of the acceptance; creates one file when asked.",
                 "permission_mode": "manual", "model": "haiku"}
        out = call("claude_hosts", action="accept_entries", entries=[entry])
        assert out["status"] == "confirm_needed", out
        assert call("claude_hosts", action="list")["entries"] == [], "accept_entries without confirm saved"
        step("2a_accept_unconfirmed", {"status": out["status"]})
        out = call("claude_hosts", action="accept_entries", entries=[entry], confirm=True)
        assert out["status"] == "ok" and out["saved"] == [entry_name] and out["rejected"] == [], out
        listed = call("claude_hosts", action="list")
        assert [e["name"] for e in listed["entries"]] == [entry_name], listed
        step("2b_accept_confirmed", {"status": out["status"]})

        # 3. start
        out = call("claude_sessions", action="start", entry=entry_name, prompt=PROMPT)
        if out["status"] == "error" and "trust" in out.get("error", "").lower():
            pytest.fail("the project folder is not trusted; open %s once with `claude`. %r" % (ROOT, out))
        assert out["status"] == "ok", out
        assert SHORT_ID.fullmatch(out["id"]), out
        assert out["name"].startswith("hermes-%s-" % entry_name), out
        assert (out["host"], out["permission_mode"], out["command"]) == (ALIAS, "manual", "claude"), out
        session = out["id"]
        assert started_ids == [session]
        step("3_start", {"status": out["status"]})

        # 4. the watcher answers the one request with the fake model's allow
        def decided():
            doubted = [{"tool": p["tool"], "input": p["tool_input"]} for p in ctx.llm.prompts
                       if not p["verdict"].startswith("allow")]
            doubted += [{"tool": e.get("tool_name"), "input": e.get("tool_input"), "reason": e.get("reason")}
                        for e in (ctx.state.get("inbox_events") or []) if e.get("kind") == "doubt"]
            if doubted:
                raise AssertionError("step 4: a request was doubted instead of allowed (asked for Bash %r): %r"
                                     % (EXPECTED_COMMAND, doubted))
            return ctx.state.get("judge_decisions")

        decisions = poll(decided, WAIT_ALLOW_S)
        assert decisions, "no permission decision within %ss: %r" % (WAIT_ALLOW_S, diagnose())
        assert len(decisions) == 1, decisions
        [decision] = decisions
        assert (decision["decision"], decision["by"], decision["tool_name"]) == ("allow", "hermes", "Bash"), decision
        judged = decision["tool_input"].get("command", "")
        assert allowed_command(judged, project), decision
        assert len(ctx.llm.prompts) == 1, "expected exactly one judged request: %r" % ctx.llm.prompts
        assert ctx.llm.prompts[0]["tool_input"].get("command") == judged
        measure["judged_command"] = judged.replace(str(project), "<project>")
        step("4a_allowed", {"decision": decision["decision"], "by": decision["by"],
                            "command": measure["judged_command"]})

        def done():
            info = agents(remote).get(session)
            return info if info is not None and info.state in ("done", "failed") else None

        info = poll(done, WAIT_DONE_S, every=2)
        assert info is not None, "session not finished within %ss: %r" % (WAIT_DONE_S, diagnose())
        assert info.state == "done", diagnose()
        assert (project / "erlaubt.txt").exists(), "the allowed command did not run: %r" % diagnose()
        wake = poll(lambda: [m for m in ctx.injected if "has finished" in m["content"]], WAIT_WAKE_S)
        # A3: the allow woke no conversation (only the finish may have).
        about_permission = [m for m in ctx.injected if "permission" in m["content"].lower()]
        assert not about_permission, "the allow woke the conversation: %r" % about_permission
        inbox_finished = [e for e in (ctx.state.get("inbox_events") or []) if e.get("kind") == "finished"]
        measure["a4"]["finished_wake"] = {
            "woken": bool(wake), "count": len(wake),
            "session_key_is_origin": bool(wake) and all(m["session_key"] == KEY for m in wake),
            "header_starts_with_tag": bool(wake) and all(m["content"].startswith("[claude-code-sessions]")
                                                         for m in wake),
            "first_line": wake[0]["content"].split("\n", 1)[0].replace(session, "<id>") if wake else None,
            "in_inbox_instead": len(inbox_finished)}
        measure["a4"]["listed_while_done"] = {"state": info.state, "status": info.status}
        step("4b_finished", {"state": info.state, "woken": bool(wake)})

        # 5. send, with the session's reply
        out = call("claude_sessions", action="send", entry=entry_name, message=MESSAGE,
                   basis="interpreted", user_words="Start a session and send it a message")
        assert out["status"] == "replied", "%r; %r" % (out, diagnose())
        assert out["id"] == session
        assert "PONG" in out["reply"], out
        assert len(handles) == 1 and handles[0].wait(0) is not None, "the messenger is still open"
        step("5_send", {"status": out["status"], "note": out.get("note")})

        # 6. result
        out = call("claude_sessions", action="result", entry=entry_name)
        assert out["status"] == "ok", out
        assert out["id"] == session
        assert isinstance(out["replies"], list) and out["replies"], out
        step("6_result", {"status": out["status"], "replies": len(out["replies"])})

        # 7. stop
        out = call("claude_sessions", action="stop", host=ALIAS, session=session)
        assert out["status"] == "ok" and out["id"] == session, out
        after_stop = agents(remote).get(session)
        measure["a4"]["listed_after_stop"] = (
            {"listed": True, "state": after_stop.state, "status": after_stop.status} if after_stop
            else {"listed": False})
        step("7_stop", {"status": out["status"]})

        # 8. remove
        out = call("claude_sessions", action="remove", host=ALIAS, session=session)
        assert out["status"] == "confirm_needed", out
        before_rm = agents(remote).get(session)
        measure["a4"]["listed_before_remove"] = bool(before_rm)
        out = call("claude_sessions", action="remove", host=ALIAS, session=session, confirm=True)
        assert out["status"] == "ok" and out["id"] == session, out
        removed_ids.add(session)
        assert session not in agents(remote), "session still listed after remove"
        measure["a4"]["listed_after_remove"] = False
        step("8_remove", {"status": out["status"]})

        out = call("claude_inbox", action="list")
        assert out["status"] == "ok", out
        measure["inbox_at_end"] = [{"kind": e.get("kind")} for e in out["events"]]
        measure["llm_prompts_total"] = len(ctx.llm.prompts)
        measure["injected_total"] = len(ctx.injected)
    except BaseException as exc:
        failure = exc
        raise
    finally:
        leftovers = []
        rm_errors = []
        for short_id in started_ids:
            try:
                sessions.stop(remote, short_id)
            except Exception:  # stopped or removed already; `rm` below decides
                pass
            try:
                sessions.remove(remote, short_id)
            except Exception as exc:
                if not (short_id in removed_ids and "No session matching" in str(exc)):
                    rm_errors.append("claude rm %s failed: %s" % (short_id, exc))
        leftovers.extend(rm_errors)
        messenger_tree, killed = [], []
        for handle in handles:
            proc = handle._proc  # test-only read of the handle's own Popen
            if proc.poll() is None:  # an ended (reaped) pid may belong to someone else by now
                messenger_tree.extend(descendants(proc.pid))
            try:
                handle.close()
            except Exception as exc:
                leftovers.append("closing a messenger failed: %r" % exc)
            if proc.poll() is None:
                proc.kill()
                proc.wait(5)
                killed.append(proc.pid)
        try:
            ctx.unload()
        except Exception as exc:
            leftovers.append("unload failed: %r" % exc)
        try:
            listing = agents(remote)
        except Exception as exc:
            listing = {}
            leftovers.append("claude agents --json failed: %r" % exc)
        listed = sorted(set(started_ids) & set(listing))
        loop_threads = [t.name for t in threading.enumerate()
                        if t.name == "claude_code_sessions-loop" and t.is_alive()]
        still_messengers = sorted(pid for pid in set(messenger_tree) if alive(pid))
        if listed:
            leftovers.append("sessions still listed: %s" % listed)
        if killed:
            leftovers.append("messenger processes had to be killed: %s" % killed)
        if still_messengers:
            leftovers.append("messenger processes still running: %s" % still_messengers)
        if loop_threads:
            leftovers.append("plugin loop thread still alive")
        # this run's traces outside .dev
        if not hook_dir_existed:
            shutil.rmtree(hook_dir, ignore_errors=True)
        else:
            for req in (hook_dir / "spool").glob("*.req"):
                try:
                    cwd = json.loads(req.read_text(encoding="utf-8")).get("cwd", "")
                except (OSError, ValueError):
                    continue
                if os.path.realpath(cwd) == os.path.realpath(project):
                    req.unlink(missing_ok=True)
                    req.with_suffix(".ans").unlink(missing_ok=True)
        shutil.rmtree(project, ignore_errors=True)
        shutil.rmtree(aux, ignore_errors=True)
        measure["cleanup"] = {"sessions_listed_after": len(listed), "rm_errors": len(rm_errors),
                              "messengers": len(handles), "messenger_processes_seen": len(set(messenger_tree)),
                              "messengers_ended": sum(h._proc.poll() is not None for h in handles),
                              "messengers_killed": len(killed), "messengers_left": len(still_messengers), "loop_thread_alive": bool(loop_threads),
                              "hook_dir_removed": not hook_dir_existed and not hook_dir.exists(),
                              "throwaway_removed": not project.exists() and not aux.exists()}
        measure["duration_s"] = round(time.monotonic() - t0, 1)
        measure["failed"] = None if failure is None else "%s: %s" % (type(failure).__name__, str(failure)[:300])
        MEASURE_DIR.mkdir(parents=True, exist_ok=True)
        (MEASURE_DIR / ("%s-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), run_id))).write_text(
            json.dumps(measure, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        with capsys.disabled():
            print("\nacceptance measurements: " + json.dumps(measure, ensure_ascii=False, default=str))
            if leftovers:
                print("acceptance leftovers: %s" % leftovers)
        if leftovers and failure is None:
            raise AssertionError("clean-up incomplete: %s" % leftovers)

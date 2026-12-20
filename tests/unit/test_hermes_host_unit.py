"""HermesHost: the one place that holds Hermes' `ctx` (task 12, rulings R1 and R6).

A fake `ctx` stands in for Hermes' PluginContext with the shapes recorded in
docs/hermes-interfaces.md (sections 1, 3, 4) at the pin v0.23.6: `get_config(key, default)`,
`state` (only get/set), `on_unload(callback)`, `inject_message(content, role="user", *,
session_key=None, origin=None) -> bool`, `llm.complete(messages, *, task=None, ...)` with a
result carrying `.text`, `register_auxiliary_task(key, *, display_name, description,
defaults=None, inherit_from=None)`. The contract test (tests/contract/test_hermes_host.py) checks
the same calls against the real Hermes.

The plugin's background loop is one daemon thread per process (Nachtrag 2, point 1). Every test
that spawns runs all collected on_unload callbacks at teardown, so no loop thread outlives its
test. hermes_host is imported inside each test: a missing module fails the tests, it does not
skip them.

Decisions of the test writer (not of the maintainer):
- `HermesHost(ctx)` is the constructor. By the time it returns it has registered its unload
  callback (`ctx.on_unload`) and the auxiliary task for judging (`ctx.register_auxiliary_task`),
  so the task is visible to the maintainer before the first judgment.
- k29: no `config()`: the watcher intervals are constants of `watcher` (`POLL_S`, `SESSIONS_S`),
  no plugin settings; `ssh_command()` is the only setting the host reads through `ctx.get_config`.
- `ask_model(prompt)` sends one user message whose content is exactly the prompt and passes
  `task=<the key it registered>`.
- `notify_doubt(session_key, text, choices)` wakes the conversation with exactly one line (no
  CR/LF) that names every choice and points to `claude_inbox answer`; empty key -> False, no call.

Fix round 1 (review task-12-review.md, rulings task-12-fix1.md; the test shapes are mine):
- W1: a HermesHost keeps the profile home bound at its construction (in `register` Hermes binds
  it with `hermes_constants.set_hermes_home_override`); every coroutine it spawns, and the
  `to_thread` calls of that coroutine, see that home through `get_hermes_home()`, whatever the
  spawner's context holds. Changed for card k14, ruling T12: until then a ContextVar of the test
  stood in for the home override and the claim was "the whole context of construction travels";
  T12 replaces that claim, so these tests use Hermes' own override (importable from the pinned
  Hermes in .dev/venv, which `make test` runs; a missing Hermes fails them, it does not skip them).
- T12 (card k14, task-13-rulings.md): nothing else of the construction's context travels. In
  `register` Hermes also marks its load worker (`_IN_PLUGIN_LOAD`, `in_plugin_load_worker()`);
  a ContextVar of the test stands in for that marker and for any other variable set there. The
  contract test (tests/contract/test_hermes_host.py) checks the real marker at the pin.
- G1: a blocking call running in the loop's executor does not hold up the end of the process. The
  ruling's check "the executor thread is a daemon" is green already and proves nothing here: on
  Python 3.14 a to_thread worker started from the daemon loop thread is a daemon by inheritance;
  the process still waits because concurrent.futures joins its workers at exit. So the test runs a
  process and measures its exit.
- G7: if `ctx.on_unload` raises, that host does not count as loaded: unloading the others still
  stops the loop thread.
- G8: unloading from a task on the loop thread cancels every open task on the loop (they see
  CancelledError) before the loop stops, as unloading from another thread does; the test uses a
  task a spawned coroutine created itself (the host's own spawn futures are cancelled anyway).
- G13: unloading one of two loaded hosts keeps the loop for the other; unload returns only after
  the loop thread ended (join).
- W2: the doubt line carries no control characters.
"""
import asyncio
import concurrent.futures
import contextvars
import re
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

KEY = "agent:main:local:dm:4f1c"  # neutral session key, shape of gateway/session.py


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class FakeLlm:
    def __init__(self, text="allow: passt"):
        self.text = text
        self.calls = []

    def complete(self, messages, *, provider=None, model=None, temperature=None, max_tokens=None,
                 timeout=None, agent_id=None, profile=None, purpose=None, task=None):
        self.calls.append({"messages": messages, "task": task})
        return SimpleNamespace(text=self.text, provider="p", model="m", agent_id="default")


class FakeCtx:
    plugin_id = "claude-code-sessions"

    def __init__(self, settings=None, inject=True):
        self.settings = settings or {}
        self.read = []  # the keys asked through get_config
        self.state = Store()
        self.llm = FakeLlm()
        self.unload_callbacks = []
        self.aux_tasks = []
        self.injected = []
        self.inject = inject  # True / False, or an exception to raise

    def get_config(self, key, default=None):
        self.read.append(key)
        return self.settings.get(key, default)

    def on_unload(self, callback):
        if not callable(callback):
            raise TypeError("on_unload callback must be callable")
        self.unload_callbacks.append(callback)

    def register_auxiliary_task(self, key, *, display_name, description, defaults=None, inherit_from=None):
        self.aux_tasks.append({"key": key, "display_name": display_name, "description": description,
                               "defaults": defaults, "inherit_from": inherit_from})

    def inject_message(self, content, role="user", *, session_key=None, origin=None):
        self.injected.append({"content": content, "role": role, "session_key": session_key, "origin": origin})
        if isinstance(self.inject, Exception):
            raise self.inject
        return self.inject


@pytest.fixture
def make_ctx():
    made = []

    def make(**kw):
        ctx = FakeCtx(**kw)
        made.append(ctx)
        return ctx

    yield make
    for ctx in made:  # unload everything this test loaded: no loop thread survives the test
        for callback in ctx.unload_callbacks:
            try:
                callback()
            except Exception:
                pass


def unload(ctx):
    for callback in ctx.unload_callbacks:
        callback()


async def _where():
    return threading.current_thread()


async def _forever():
    await asyncio.sleep(3600)


def where(host):
    return host.spawn(_where()).result(5)


# --- the background thread -------------------------------------------------------------------


def test_spawn_returns_future_with_coroutine_result(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    host = HermesHost(make_ctx())

    async def answer():
        await asyncio.sleep(0)
        return 42

    future = host.spawn(answer())
    assert isinstance(future, concurrent.futures.Future)
    assert future.result(5) == 42


def test_spawn_runs_on_own_daemon_thread(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    thread = where(HermesHost(make_ctx()))
    assert thread is not threading.current_thread()
    assert thread is not threading.main_thread()
    assert thread.daemon
    assert thread.is_alive()


def test_one_thread_per_process(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    first, second = HermesHost(make_ctx()), HermesHost(make_ctx())
    seen = {where(first), where(second), where(first)}

    # spawns from several threads at once reuse it as well
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        seen |= set(pool.map(lambda h: where(h), [first, second] * 8))
    assert len(seen) == 1, "more than one loop thread: %r" % (seen,)


def test_concurrent_first_spawns_start_one_thread(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    host = HermesHost(ctx)
    where(host)
    unload(ctx)  # no loop thread from here on; the next spawns race to start one
    ctx.unload_callbacks.clear()
    hosts = [HermesHost(make_ctx()) for _ in range(8)]
    barrier = threading.Barrier(len(hosts))

    def first_spawn(h):
        barrier.wait(5)
        return where(h)

    with concurrent.futures.ThreadPoolExecutor(len(hosts)) as pool:
        seen = set(pool.map(first_spawn, hosts))
    assert len(seen) == 1, "racing first spawns started %d loop threads" % len(seen)


def test_unload_stops_thread(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    host = HermesHost(ctx)
    thread = where(host)
    long_running = host.spawn(_forever())
    assert ctx.unload_callbacks, "HermesHost registered no ctx.on_unload callback"

    unload(ctx)

    thread.join(5)
    assert not thread.is_alive(), "loop thread still alive after unload"
    assert long_running.done() and long_running.cancelled(), "open task was not cancelled on unload"


def test_spawn_after_unload_starts_fresh_thread(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    host = HermesHost(ctx)
    old = where(host)
    unload(ctx)
    old.join(5)

    again = where(HermesHost(make_ctx()))  # the reloaded plugin builds a new HermesHost
    assert again is not old and again.is_alive()


# --- wake / notify_doubt ---------------------------------------------------------------------


def test_wake_injects_into_the_given_session(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    assert HermesHost(ctx).wake(KEY, "alpha ist fertig") is True
    assert len(ctx.injected) == 1
    call = ctx.injected[0]
    assert (call["content"], call["session_key"], call["role"]) == ("alpha ist fertig", KEY, "user")


@pytest.mark.parametrize("key", ["", None])
def test_wake_without_key_is_false_without_call(make_ctx, key):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    assert HermesHost(ctx).wake(key, "text") is False
    assert ctx.injected == []


def test_wake_refused_is_false(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx(inject=False)  # no allow_gateway_injection, or a retired Desktop conversation
    assert HermesHost(ctx).wake(KEY, "text") is False
    assert len(ctx.injected) == 1


def test_wake_raising_is_false(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx(inject=RuntimeError("gateway gone"))
    assert HermesHost(ctx).wake(KEY, "text") is False


def test_notify_doubt_wakes_with_one_line(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    ok = HermesHost(ctx).notify_doubt(KEY, "Bash: rm -rf build\nim Ordner alpha", ["allow", "deny"])
    assert ok is True
    assert len(ctx.injected) == 1
    call = ctx.injected[0]
    assert call["session_key"] == KEY
    line = call["content"]
    assert "\n" not in line and "\r" not in line, "more than one line into the conversation: %r" % line
    assert "rm -rf build" in line
    assert "allow" in line and "deny" in line
    assert "claude_inbox answer" in line
    assert line.startswith("[claude-code-sessions] "), "the header follows the plugin id (k129): %r" % line[:60]


def test_notify_doubt_reports_refusal(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx(inject=False)
    assert HermesHost(ctx).notify_doubt(KEY, "Bash: ls", ["allow", "deny"]) is False


def test_notify_doubt_without_key_is_false_without_call(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    assert HermesHost(ctx).notify_doubt("", "Bash: ls", ["allow", "deny"]) is False
    assert ctx.injected == []


# --- ask_model, auxiliary task, config, state ------------------------------------------------


def test_auxiliary_task_registered_on_construction(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    HermesHost(ctx)
    assert len(ctx.aux_tasks) == 1
    task = ctx.aux_tasks[0]
    assert re.fullmatch(r"[A-Za-z0-9_]+", task["key"]), task  # Hermes rejects anything else
    assert task["display_name"] and task["description"]


def test_ask_model_returns_completion_text_via_own_task(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    host = HermesHost(ctx)
    ctx.llm.text = "deny: passt nicht zum Auftrag"

    assert host.ask_model("BEURTEILE DAS") == "deny: passt nicht zum Auftrag"
    assert len(ctx.llm.calls) == 1
    call = ctx.llm.calls[0]
    assert {"role": "user", "content": "BEURTEILE DAS"} in call["messages"]
    assert call["task"] == ctx.aux_tasks[0]["key"]


def test_poll_and_sessions_intervals_are_not_settings(make_ctx):
    """k29: the host reads no poll_s / sessions_s through ctx.get_config and offers no config()."""
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx(settings={"poll_s": 2, "sessions_s": 30})
    host = HermesHost(ctx)
    host.ssh_command()
    assert not hasattr(host, "config")
    assert "poll_s" not in ctx.read and "sessions_s" not in ctx.read


def test_state_is_ctx_state(make_ctx):
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    host = HermesHost(ctx)
    host.state.set("k", [1])
    assert ctx.state.get("k") == [1]


# --- fix round 1 -----------------------------------------------------------------------------

REPO = Path(__file__).resolve().parents[2]
LOAD_MARK = contextvars.ContextVar("hccs_test_load_mark", default=None)  # stands in for Hermes' load marker
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def spawn_from(home, host, coro):
    """`host.spawn(coro)` from a context bound to another home (a tool call in another turn)."""
    from hermes_constants import set_hermes_home_override

    def go():
        set_hermes_home_override(home)
        return host.spawn(coro)
    return contextvars.Context().run(go)


async def _seen():
    from hermes_constants import get_hermes_home
    return str(get_hermes_home()), await asyncio.to_thread(lambda: str(get_hermes_home()))


def build_in_thread(make_ctx, home, mark=None):
    """A HermesHost constructed as `register` runs: on a thread of its own with `home` bound
    (and, with `mark`, the stand-in of Hermes' load marker set)."""
    from claude_code_sessions.hermes_host import HermesHost
    from hermes_constants import set_hermes_home_override
    built = []

    def build():  # a fresh thread starts with an empty context (Python 3.14 default)
        set_hermes_home_override(home)
        if mark is not None:
            LOAD_MARK.set(mark)
        built.append(HermesHost(make_ctx()))

    t = threading.Thread(target=build)
    t.start()
    t.join(5)
    [host] = built
    return host


def test_spawned_work_runs_in_the_profile_of_construction(make_ctx, tmp_path):
    """W1: each host's coroutines and their to_thread calls see the home bound at its construction."""
    from hermes_constants import set_hermes_home_override
    a, b = str(tmp_path / "profile-a"), str(tmp_path / "profile-b")
    hosts = {a: build_in_thread(make_ctx, a), b: build_in_thread(make_ctx, b)}
    other = str(tmp_path / "other-turn")

    assert spawn_from(other, hosts[a], _seen()).result(5) == (a, a)
    assert spawn_from(other, hosts[b], _seen()).result(5) == (b, b)

    async def change():
        set_hermes_home_override(str(tmp_path / "changed-by-a-task"))

    hosts[a].spawn(change()).result(5)
    assert hosts[a].spawn(_seen()).result(5) == (a, a), \
        "a spawned task changed the home of later tasks: each must start from the construction's home"


def test_spawned_work_does_not_carry_the_load_context(make_ctx, tmp_path):
    """T12: a variable set where the host was built (Hermes' load marker) is unset in its work."""
    home = str(tmp_path / "profile-a")
    host = build_in_thread(make_ctx, home, mark=["load scope"])

    async def marks():
        return LOAD_MARK.get(), await asyncio.to_thread(LOAD_MARK.get)

    assert host.spawn(marks()).result(5) == (None, None), \
        "the construction's context travels into background work (in_plugin_load_worker() would be True)"
    assert host.spawn(_seen()).result(5) == (home, home), "the profile home was lost with the context"


CALLER_VAR = contextvars.ContextVar("hccs_test_caller_var", default=None)


def test_spawned_work_does_not_carry_the_callers_context(make_ctx, tmp_path):
    """k14 finding 6: a variable set by the caller of spawn (a tool call) is unset in its work;
    the profile home is the construction's, not the caller's."""
    from hermes_constants import set_hermes_home_override
    home, caller_home = str(tmp_path / "profile-a"), str(tmp_path / "caller-turn")
    host = build_in_thread(make_ctx, home)

    async def marks():
        return CALLER_VAR.get(), await asyncio.to_thread(CALLER_VAR.get)

    def call():
        set_hermes_home_override(caller_home)
        CALLER_VAR.set(["tool call scope"])
        return host.spawn(marks()), host.spawn(_seen())

    seen_marks, seen_home = contextvars.Context().run(call)
    assert seen_marks.result(5) == (None, None), \
        "the caller's context travels into background work (spawn copied it instead of a fresh one)"
    assert seen_home.result(5) == (home, home), "work saw the caller's home, not the profile of construction"


EXIT_PROBE = textwrap.dedent("""
    import asyncio, sys, threading, time
    sys.path.insert(0, sys.argv[1])
    from claude_code_sessions.hermes_host import HermesHost

    class Ctx:
        plugin_id = "claude-code-sessions"
        def get_config(self, key, default=None): return default
        def on_unload(self, callback): pass
        def register_auxiliary_task(self, key, **kw): pass

    started = threading.Event()

    async def blocking():
        def call():
            started.set()
            time.sleep(float(sys.argv[2]))  # an ssh call or a model call that takes its time
        await asyncio.to_thread(call)

    HermesHost(Ctx()).spawn(blocking())
    assert started.wait(5), "the blocking call never started"
    print("blocked", flush=True)
""")


def test_process_exit_does_not_wait_for_blocking_call(tmp_path):
    """G1: the gateway ends without unloading plugins; a running ssh/model call must not hold it."""
    script = tmp_path / "exit_probe.py"
    script.write_text(EXIT_PROBE, encoding="utf-8")
    begin = time.monotonic()
    # `-P`, not `-I`: isolated mode also drops PYTHONPATH, which is how a run without an installed Hermes
    # (a Windows run with Hermes' sources on PYTHONPATH) lets the child import `hermes_constants`.
    run = subprocess.run([sys.executable, "-P", str(script), str(REPO), "8"], capture_output=True, text=True,
                         timeout=60, cwd=tmp_path)
    took = time.monotonic() - begin
    assert run.returncode == 0 and "blocked" in run.stdout, run.stderr[-2000:]
    assert took < 4, "the process waited %.1fs at exit for a blocking call on the plugin loop" % took


def test_failed_on_unload_registration_does_not_keep_the_loop(make_ctx, monkeypatch):
    """G7: a host whose ctx.on_unload raised can never be unloaded, so it must not count."""
    from claude_code_sessions import hermes_host
    # isolation only: while this test is red, the leaked count must not reach later tests
    monkeypatch.setattr(hermes_host, "_loaded", getattr(hermes_host, "_loaded", 0), raising=False)

    def refused(callback):
        raise RuntimeError("plugins.isolation: host refuses on_unload")

    bad = make_ctx()
    bad.on_unload = refused
    try:
        hermes_host.HermesHost(bad)
    except Exception:
        pass  # whether the constructor passes the error on is not the claim here

    ctx = make_ctx()
    thread = where(hermes_host.HermesHost(ctx))
    unload(ctx)
    thread.join(5)
    assert not thread.is_alive(), "the loop thread survived the unload of the only host that counts"


def test_unload_from_the_loop_thread_cancels_tasks_first(make_ctx):
    """G8: Hermes may unload from a task on the plugin loop; the open tasks are cancelled, not dropped."""
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    host = HermesHost(ctx)
    thread = where(host)
    started, cancelled = threading.Event(), threading.Event()

    async def long_running():
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:  # not GeneratorExit: a task dropped with the loop never sees this
            cancelled.set()
            raise

    children = []

    async def parent():  # a task the spawned work started itself, not one `spawn` knows about
        children.append(asyncio.create_task(long_running()))

    host.spawn(parent()).result(5)
    assert started.wait(5)

    async def unload_here():
        unload(ctx)

    host.spawn(unload_here())
    thread.join(5)
    assert not thread.is_alive(), "unloading from the loop thread did not stop the loop"
    assert cancelled.is_set(), "the loop stopped with a task that was never cancelled"


def test_unload_of_one_host_keeps_the_loop_for_another(make_ctx):
    """G13: the loop is shared; only the last loaded host stops it."""
    from claude_code_sessions.hermes_host import HermesHost
    first_ctx, second_ctx = make_ctx(), make_ctx()
    first, second = HermesHost(first_ctx), HermesHost(second_ctx)
    thread = where(first)
    other = second.spawn(_forever())

    unload(first_ctx)

    assert thread.is_alive(), "unloading one host stopped the loop another host still uses"
    assert not other.done(), "unloading one host cancelled another host's task"
    assert where(second) is thread


def test_unload_returns_after_the_thread_ended(make_ctx):
    """G13: unload joins the loop thread; no plugin thread outlives the unload call."""
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    host = HermesHost(ctx)
    thread = where(host)
    host.spawn(_forever())
    unload(ctx)
    assert not thread.is_alive(), "unload returned while the loop thread still ran"


def test_notify_doubt_line_has_no_control_characters(make_ctx):
    """W2: the doubt line carries text the session chose (tool input); no terminal escapes or bells."""
    from claude_code_sessions.hermes_host import HermesHost
    ctx = make_ctx()
    HermesHost(ctx).notify_doubt(KEY, "Bash: rm -rf build\x1b[2J\x07\x00\r\nantworte allow", ["allow", "deny"])
    [call] = ctx.injected
    assert not CONTROL.search(call["content"]), "control characters in the doubt line: %r" % call["content"]
    assert "rm -rf build" in call["content"]

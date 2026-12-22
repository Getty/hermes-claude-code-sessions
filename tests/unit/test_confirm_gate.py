"""The confirmation gate (card k50; docs/architecture.md 11, docs/hermes-interfaces.md 8c).

A `pre_tool_call` hook of the plugin turns a call with `confirm` on a confirmation-requiring action
into Hermes' own approval (`approve`), or blocks it; the handler acts on a confirmed action only for
a call the hook approved. No Hermes, no ssh, no Claude session: the hook is called as Hermes calls
it (keyword arguments), the handlers are the real ones on a registry file under tmp_path, and every
way to a machine is trapped.

Decisions of the test writer (not of the maintainer); the worker takes these names:
- New module `claude_code_sessions/confirm_gate.py`, process memory behind a `threading.Lock`:
  - `pre_tool_call(tool_name, args, session_id="", tool_call_id="", **_) -> dict | None`, the hook
    function `__init__.register` passes to `ctx.register_hook("pre_tool_call", ...)`. Sync, no ssh,
    no file I/O.
  - `store_preview(session_id, tool_name, args, description) -> None`: what a handler calls when it
    returns `confirm_needed`; key = (session_id, tool_name, canonical args). `args` are the
    handler's arguments (they may carry `confirm`, `mcp_servers`, None and "" values: the key drops
    them). A newer preview for the same key replaces the older one.
  - `reset() -> None`: forgets every preview and every approval mark (tests/conftest.py calls it
    before each test when the module exists).
  - `PREVIEW_TTL_S` (seconds a preview serves) and `monotonic` (module attribute, default
    `time.monotonic`, the clock the store reads): the expiry test replaces `monotonic`.
- The three tool entry points take the calling conversation as a keyword: `tools.claude_hosts(args,
  deps, session_id="")`, same for `claude_sessions` and `claude_inbox`. `__init__._handler` passes
  Hermes' `session_id` context kwarg (the same value the hook gets, 8c "Kennt der Handler ...").
  A handler that returns `confirm_needed` calls `confirm_gate.store_preview(session_id, tool, args,
  result["description"])`; with `confirm: true` on an action of 11 it takes the approval mark
  (session_id, tool, canonical args) and without one answers `confirm_needed` and does nothing.
- The hook's `block` message says to call without `confirm` first (text holds "confirm")
  and the approve `rule_key` starts with `claude-code-sessions` (the plugin id) and holds the
  `tool_call_id`; two previews with the same `tool_call_id` get different keys.
"""
from __future__ import annotations

import importlib
import json
import threading
from pathlib import Path

import pytest

from claude_code_sessions import discovery, permissions, registry, remote, sessions
from claude_code_sessions.remote import Remote

REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
    default_command: claude
    messenger_command: claude
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: Pflegt die Distribution Alpha
"""

SID = "20261211_101500_ab12cd"
OTHER_SID = "20261211_101500_ff99ee"
CALL = "call_0"

ENTRIES = [
    {"name": "delta", "host": "box1", "path": "/srv/dev/delta", "description": "Pflegt Delta"},
    {"name": "omega", "host": "box1", "path": "/srv/dev/omega", "description": "Pflegt Omega"},
]

# The five confirmation-requiring actions of docs/architecture.md 11 with arguments as a model sends them.
GATED = {
    "add": ("claude_hosts", {"action": "add", "host": "box3"}),
    "accept_entries": ("claude_hosts", {"action": "accept_entries", "entries": ENTRIES}),
    "start": ("claude_sessions", {"action": "start", "entry": "alpha", "prompt": "Mach die Tests gruen",
                                  "permission_mode": "bypassPermissions"}),
    "stop": ("claude_sessions", {"action": "stop", "session": "3f9a1c20", "host": "box1"}),
    "remove": ("claude_sessions", {"action": "remove", "session": "3f9a1c20", "host": "box1"}),
}
GATED_IDS = list(GATED)
DESCRIPTION = "Beschreibung der Vorschau: das hier wird dem Nutzer gezeigt"


def gate():
    return importlib.import_module("claude_code_sessions.confirm_gate")  # missing module: the tests fail


@pytest.fixture(autouse=True)
def fresh():
    try:
        importlib.import_module("claude_code_sessions.confirm_gate").reset()
    except ImportError:
        pass
    yield


@pytest.fixture
def traps(monkeypatch):
    """Nothing here may reach a machine; the hook in particular never runs ssh."""
    hits = []

    def trap(name):
        def f(*a, **k):
            hits.append(name)
            raise RuntimeError("real ssh attempted through %s" % name)
        return f

    for module, name in [(remote, "run"), (remote, "spawn"), (discovery, "run"), (permissions, "run")]:
        monkeypatch.setattr(module, name, trap("%s.%s" % (module.__name__, name)))
    for name in ("start", "stop", "remove", "list_sessions"):
        monkeypatch.setattr(sessions, name, trap("sessions.%s" % name))
    yield hits
    assert hits == [], "reached a machine: %s" % hits


class FakeHermes:
    def __init__(self):
        self.state = {}

    def current_session_key(self):
        return "agent:main:local:dm:4f1c"


@pytest.fixture
def tools_env(tmp_path, traps):
    tools = importlib.import_module("claude_code_sessions.tools")
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(REGISTRY, encoding="utf-8")
    deps = tools.Deps(hermes=FakeHermes(), registry_path=path, remote=lambda alias: Remote(host=alias))

    class Env:
        def call(self, tool, session_id=SID, **args):
            out = json.loads(getattr(tools, tool)(args, deps, session_id=session_id))
            assert isinstance(out, dict) and "status" in out, out
            return out

        registry = path

        def names(self):
            return sorted(registry.load(path).entries)

    return Env()


def hook(tool, args, *, session_id=SID, tool_call_id=CALL, **extra):
    """Call the hook as Hermes does: keyword arguments (hermes-interfaces 8c, kwargs)."""
    return gate().pre_tool_call(tool_name=tool, args=dict(args), session_id=session_id, tool_call_id=tool_call_id,
                                task_id="t1", turn_id="u1", **extra)


def preview(tool, args, *, session_id=SID, description=DESCRIPTION):
    gate().store_preview(session_id, tool, dict(args), description)


# --- when the hook stays out of it ----------------------------------------------------------


@pytest.mark.parametrize("which", GATED_IDS)
@pytest.mark.parametrize("confirm", ["absent", None, False, "false"])
def test_no_confirm_request_is_none(which, confirm):
    """No `confirm` (absent, None, False, "false"): nothing to gate, Hermes proceeds as before."""
    tool, args = GATED[which]
    args = dict(args) if confirm == "absent" else {**args, "confirm": confirm}
    preview(tool, GATED[which][1])  # a waiting preview does not make the hook speak
    assert hook(tool, args) is None


@pytest.mark.parametrize("tool,args", [
    ("claude_hosts", {"action": "list"}),
    ("claude_hosts", {"action": "scan", "host": "box1"}),
    ("claude_sessions", {"action": "list"}),
    ("claude_sessions", {"action": "send", "entry": "alpha", "message": "hallo", "basis": "interpreted",
                         "user_words": "sag hallo"}),
    ("claude_sessions", {"action": "result", "entry": "alpha"}),
    ("claude_sessions", {"action": "open", "project": "alpha"}),
    # k102: following a session and letting it go change nothing on it, so no yes is asked (architecture 6.8)
    ("claude_sessions", {"action": "follow", "host": "box1", "session": "3f9a1c20"}),
    ("claude_sessions", {"action": "unfollow", "host": "box1", "session": "3f9a1c20"}),
    ("claude_inbox", {"action": "list"}),
    ("claude_inbox", {"action": "answer", "id": "ev-1", "decision": "allow", "basis": "user_said",
                      "user_words": "ja"}),
    ("terminal", {"command": "rm -rf build"}),
    ("some_other_plugin_tool", {"action": "add", "host": "box3"}),
    ("claude_hosts", {"action": "nonsense"}),
    ("claude_hosts", {}),
])
def test_other_tools_and_actions_are_none_even_with_confirm(tool, args):
    assert hook(tool, {**args, "confirm": True}) is None


@pytest.mark.parametrize("action", ["follow", "unfollow"])
def test_following_and_letting_go_are_not_among_the_gated_actions(action):
    """k102: the hook and the handler share one list of what asks for a yes; follow and unfollow are not on it."""
    assert action not in gate().CONFIRMING["claude_sessions"]
    assert not gate().gated("claude_sessions", {"action": action, "confirm": True})


# --- no preview, no yes ----------------------------------------------------------------------


@pytest.mark.parametrize("which", GATED_IDS)
@pytest.mark.parametrize("confirm", [True, "true"])
def test_confirm_without_a_preview_is_blocked(which, confirm):
    tool, args = GATED[which]
    out = hook(tool, {**args, "confirm": confirm})
    assert out is not None and out["action"] == "block", out
    assert "confirm" in out["message"], "the block must tell the model to call without confirm first"
    assert out["message"].strip()


# --- the preview becomes the dialog ----------------------------------------------------------


@pytest.mark.parametrize("which", GATED_IDS)
def test_confirm_with_the_matching_preview_approves_with_its_description(which):
    tool, args = GATED[which]
    preview(tool, args, description="Dialogtext " + which)
    out = hook(tool, {**args, "confirm": True}, tool_call_id="call_77")
    assert out["action"] == "approve", out
    assert out["message"] == "Dialogtext " + which
    assert out["rule_key"].startswith("claude-code-sessions"), out["rule_key"]
    assert "call_77" in out["rule_key"]


@pytest.mark.parametrize("confirm", ["true", "TRUE", "yes", 1, " true "])
def test_any_confirm_value_but_the_negatives_counts_as_a_request(confirm):
    """Hermes coerces after the hook (hermes-interfaces 8c): the string "true" reaches the handler as True,
    so the hook must not read it as 'no confirm'."""
    tool, args = GATED["accept_entries"]
    preview(tool, args)
    out = hook(tool, {**args, "confirm": confirm})
    assert out is not None and out["action"] == "approve", out


@pytest.mark.parametrize("which", GATED_IDS)
def test_a_preview_serves_one_approval(which):
    """A second confirm with the same arguments (retry after deny or timeout, a parallel duplicate) is
    blocked until a new preview exists."""
    tool, args = GATED[which]
    preview(tool, args)
    assert hook(tool, {**args, "confirm": True})["action"] == "approve"
    again = hook(tool, {**args, "confirm": True})
    assert again["action"] == "block", again
    preview(tool, args)
    assert hook(tool, {**args, "confirm": True})["action"] == "approve", "a new preview serves again"


def test_parallel_duplicates_get_one_approval():
    tool, args = GATED["remove"]
    preview(tool, args)
    results, barrier = [], threading.Barrier(12)

    def run():
        barrier.wait()
        results.append(hook(tool, {**args, "confirm": True}))

    threads = [threading.Thread(target=run) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(results) == 12
    assert sorted(r["action"] for r in results) == ["approve"] + ["block"] * 11


# --- what the preview is keyed by -------------------------------------------------------------


@pytest.mark.parametrize("which,changed", [
    ("stop", {"host": "box9"}),                         # another host
    ("stop", {"session": "9d42e8a1"}),                  # another session id
    ("stop", {"action": "remove"}),                     # another action on the same session
    ("remove", {"action": "stop"}),
    ("start", {"prompt": "etwas ganz anderes"}),        # another prompt
    ("start", {"permission_mode": "acceptEdits"}),
    ("start", {"entry": "beta"}),
    ("start", {"mcp": "disable"}),                      # an argument the preview did not have
    ("accept_entries", {"entries": list(reversed(ENTRIES))}),   # the order of entries belongs to the key
    ("accept_entries", {"entries": ENTRIES[:1]}),
    ("accept_entries", {"entries": [{**ENTRIES[0], "path": "/srv/dev/other"}, ENTRIES[1]]}),
    ("add", {"host": "box9"}),
])
def test_any_changed_argument_is_blocked(which, changed):
    tool, args = GATED[which]
    preview(tool, args)
    out = hook(tool, {**args, **changed, "confirm": True})
    assert out["action"] == "block", out
    assert hook(tool, {**args, "confirm": True})["action"] == "approve", "the preview stays for the call it was for"


def test_the_preview_of_another_conversation_does_not_match():
    tool, args = GATED["remove"]
    preview(tool, args, session_id=OTHER_SID)
    assert hook(tool, {**args, "confirm": True}, session_id=SID)["action"] == "block"
    assert hook(tool, {**args, "confirm": True}, session_id="")["action"] == "block"
    assert hook(tool, {**args, "confirm": True}, session_id=OTHER_SID)["action"] == "approve"


def test_confirm_and_mcp_servers_do_not_belong_to_the_key():
    """The confirming `start` passes `mcp_servers` back; the preview had none (docs 8c, Schluessel)."""
    tool, args = GATED["start"]
    preview(tool, args)
    out = hook(tool, {**args, "confirm": True, "mcp_servers": ["atlas", "docs"]})
    assert out["action"] == "approve", out


def test_none_and_empty_values_do_not_belong_to_the_key():
    tool, args = GATED["start"]
    preview(tool, {**args, "model": None, "command": ""})
    assert hook(tool, {**args, "confirm": True})["action"] == "approve"
    preview(tool, args)
    assert hook(tool, {**args, "mcp": "", "session": None, "confirm": True})["action"] == "approve"


def test_the_order_of_arguments_does_not_matter():
    tool, args = GATED["start"]
    preview(tool, dict(reversed(list(args.items()))))
    assert hook(tool, {**args, "confirm": True})["action"] == "approve"


def test_a_newer_preview_of_the_same_key_replaces_the_older_one():
    tool, args = GATED["stop"]
    preview(tool, args, description="alt")
    preview(tool, args, description="neu")
    assert hook(tool, {**args, "confirm": True})["message"] == "neu"
    assert hook(tool, {**args, "confirm": True})["action"] == "block", "replaced, not stacked"


def test_an_expired_preview_does_not_match(monkeypatch):
    g = gate()
    if not (hasattr(g, "monotonic") and hasattr(g, "PREVIEW_TTL_S")):
        pytest.skip("confirm_gate does not expose its clock (`monotonic`) and `PREVIEW_TTL_S`")
    now = [1000.0]
    monkeypatch.setattr(g, "monotonic", lambda: now[0])
    tool, args = GATED["remove"]
    preview(tool, args)
    now[0] += g.PREVIEW_TTL_S + 1
    assert hook(tool, {**args, "confirm": True})["action"] == "block"
    preview(tool, args)
    now[0] += g.PREVIEW_TTL_S - 1
    assert hook(tool, {**args, "confirm": True})["action"] == "approve", "a preview inside the TTL still serves"


# --- the rule key that "always" writes ---------------------------------------------------------


@pytest.mark.parametrize("call_id", ["", CALL, "call_8f3a2b1c4d5e"])
def test_rule_key_differs_between_two_previews_with_the_same_tool_call_id(call_id):
    """tool_call_id is not unique at the pin (empty, `call_0` every turn): a later call must never meet
    an earlier 'always'. A random value per preview keeps the keys apart."""
    tool, args = GATED["accept_entries"]
    keys = []
    for _ in range(2):
        preview(tool, args)
        keys.append(hook(tool, {**args, "confirm": True}, tool_call_id=call_id)["rule_key"])
    assert keys[0] != keys[1], keys
    for key in keys:
        assert key.startswith("claude-code-sessions"), key
        assert call_id in key


def test_rule_key_differs_between_tools_and_actions_for_one_call_id():
    keys = set()
    for which in GATED_IDS:
        tool, args = GATED[which]
        preview(tool, args)
        keys.add(hook(tool, {**args, "confirm": True})["rule_key"])
    assert len(keys) == len(GATED_IDS)


def test_the_hook_runs_no_ssh_and_touches_no_file(traps, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tool, args = GATED["add"]
    hook(tool, {**args, "confirm": True})
    preview(tool, args)
    hook(tool, {**args, "confirm": True})
    assert list(tmp_path.iterdir()) == []


def test_the_hook_takes_what_hermes_adds_and_survives_missing_context():
    tool, args = GATED["stop"]
    preview(tool, args, session_id="")
    out = gate().pre_tool_call(tool, {**args, "confirm": True}, extra_future_kwarg=1)  # no session, no call id
    assert out["action"] == "approve", out


# --- the handler: the preview it stores and the mark it wants ----------------------------------


def test_accept_entries_description_names_the_entries(tools_env):
    out = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    assert out["status"] == "confirm_needed"
    for entry in ENTRIES:
        for field in ("name", "host", "path"):
            assert entry[field] in out["description"], (field, out["description"])


def test_a_handler_that_asks_stores_exactly_its_description_as_the_preview(tools_env):
    out = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    approved = hook("claude_hosts", {"action": "accept_entries", "entries": ENTRIES, "confirm": True})
    assert approved["action"] == "approve", approved
    assert approved["message"] == out["description"]


def test_the_preview_of_the_handler_belongs_to_its_conversation(tools_env):
    tools_env.call("claude_hosts", action="add", host="box3", session_id=OTHER_SID)
    assert hook("claude_hosts", {"action": "add", "host": "box3", "confirm": True})["action"] == "block"
    assert hook("claude_hosts", {"action": "add", "host": "box3", "confirm": True},
                session_id=OTHER_SID)["action"] == "approve"


def test_the_handler_alone_with_confirm_true_does_nothing(tools_env):
    """No hook ran (ctx.dispatch_tool of another plugin, a dispatcher that failed open): a confirmed call
    without the approval mark only asks again."""
    out = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True)
    assert out["status"] == "confirm_needed", out
    assert tools_env.names() == ["alpha"]
    assert tools_env.registry.read_text(encoding="utf-8") == REGISTRY


def test_a_handler_without_a_mark_stores_a_preview_so_the_next_call_can_be_approved(tools_env):
    tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True)
    out = hook("claude_hosts", {"action": "accept_entries", "entries": ENTRIES, "confirm": True})
    assert out["action"] == "approve", out


def test_add_alone_with_confirm_true_reaches_no_machine(tools_env, traps):
    out = tools_env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "confirm_needed", out
    assert traps == []
    assert tools_env.registry.read_text(encoding="utf-8") == REGISTRY


def test_hook_then_handler_acts_once(tools_env):
    asked = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    assert asked["status"] == "confirm_needed"
    args = {"action": "accept_entries", "entries": ENTRIES, "confirm": True}
    assert hook("claude_hosts", args)["action"] == "approve"
    done = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True)
    assert done["status"] == "ok" and done["saved"] == ["delta", "omega"], done
    assert tools_env.names() == ["alpha", "delta", "omega"]

    # the mark was spent: the same call again, without a new hook, only asks
    registry.remove_entry(tools_env.registry, "delta")
    again = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True)
    assert again["status"] == "confirm_needed", again
    assert tools_env.names() == ["alpha", "omega"], "a spent mark must not save the entries again"


def test_the_mark_is_for_exactly_that_call(tools_env):
    tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    assert hook("claude_hosts", {"action": "accept_entries", "entries": ENTRIES, "confirm": True})["action"] == "approve"

    other = [{**ENTRIES[0], "path": "/srv/dev/elsewhere"}]       # other arguments
    assert tools_env.call("claude_hosts", action="accept_entries", entries=other,
                          confirm=True)["status"] == "confirm_needed"
    assert tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True,
                          session_id=OTHER_SID)["status"] == "confirm_needed"   # another conversation
    assert tools_env.names() == ["alpha"]

    done = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True)
    assert done["status"] == "ok", "the mark must survive the refusals of calls it was not for"


def test_a_mark_is_not_a_blank_cheque_for_other_actions(tools_env, traps):
    """An approved accept_entries leaves nothing that lets an `add` of the same conversation run."""
    tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    assert hook("claude_hosts", {"action": "accept_entries", "entries": ENTRIES, "confirm": True})["action"] == "approve"
    out = tools_env.call("claude_hosts", action="add", host="box3", confirm=True)
    assert out["status"] == "confirm_needed", out
    assert traps == []


@pytest.mark.parametrize("confirm", [False, None, "true", 1])
def test_only_a_boolean_true_with_a_mark_executes(tools_env, confirm):
    tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    assert hook("claude_hosts", {"action": "accept_entries", "entries": ENTRIES, "confirm": True})["action"] == "approve"
    out = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=confirm)
    assert out["status"] == "confirm_needed", out
    assert tools_env.names() == ["alpha"]


def test_other_actions_need_no_mark(tools_env):
    assert tools_env.call("claude_hosts", action="list")["status"] == "ok"
    assert tools_env.call("claude_hosts", action="list", confirm=True)["status"] == "ok"


# --- k50 review, round 1 -----------------------------------------------------------------------


def test_a_denied_dialog_leaves_no_spare_mark_for_the_approved_retry(tools_env):
    """Deny: the hook approved (mark left), Hermes asked, the user said no, the handler never ran. The retry is
    previewed again and approved; after it ran, no mark of the denied round may be left over, or a call that skips
    the hook (another plugin's ctx.dispatch_tool) with the same arguments would act."""
    asked = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    assert asked["status"] == "confirm_needed"
    args = {"action": "accept_entries", "entries": ENTRIES, "confirm": True}
    assert hook("claude_hosts", args)["action"] == "approve"          # ... and the user denied: no handler call

    tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)            # the retry's preview
    assert hook("claude_hosts", args)["action"] == "approve"
    done = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True)
    assert done["status"] == "ok", done

    registry.remove_entry(tools_env.registry, "delta")
    again = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES, confirm=True)  # no hook
    assert again["status"] == "confirm_needed", "a mark of the denied round survived: %s" % again
    assert tools_env.names() == ["alpha", "omega"]


def test_when_hermes_type_repair_cannot_be_imported_the_gate_fails_closed(tools_env, monkeypatch):
    """No type repair, no way to tell whether the call is the previewed one: no preview is stored, the hook blocks,
    no mark is left, and a call without confirm still works."""
    import sys

    monkeypatch.setitem(sys.modules, "tools.arg_coercion", None)   # `import` raises ImportError
    asked = tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES)
    assert asked["status"] == "confirm_needed", "a call without confirm must still work: %s" % asked
    assert hook("claude_hosts", {"action": "list"}) is None
    args = {"action": "accept_entries", "entries": ENTRIES, "confirm": True}
    out = hook("claude_hosts", args)
    assert out is not None and out["action"] == "block", out
    assert tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES,
                          confirm=True)["status"] == "confirm_needed"
    assert tools_env.names() == ["alpha"]

    monkeypatch.undo()   # the import works again: nothing was stored or marked while it did not
    assert hook("claude_hosts", args)["action"] == "block", "a preview was stored without the type repair"
    assert tools_env.call("claude_hosts", action="accept_entries", entries=ENTRIES,
                          confirm=True)["status"] == "confirm_needed", "a mark was left without the type repair"
    assert tools_env.names() == ["alpha"]


FULL = {"name": "gamma", "host": "box1", "path": "/srv/dev/gamma", "description": "Pflegt Gamma",
        "permission_mode": "bypassPermissions", "command": "claude_with_minimax", "model": "haiku"}


def test_the_accept_entries_dialog_names_what_makes_an_entry_dangerous(tools_env):
    out = tools_env.call("claude_hosts", action="accept_entries", entries=[FULL])
    for field in ("permission_mode", "command", "model"):
        assert FULL[field] in out["description"], (field, out["description"])


def test_the_accept_entries_dialog_leaves_out_what_is_not_set(tools_env):
    out = tools_env.call("claude_hosts", action="accept_entries", entries=[ENTRIES[0]])
    for word in ("bypassPermissions", "claude_with_minimax", "haiku", "None"):
        assert word not in out["description"], (word, out["description"])


def test_the_accept_entries_dialog_says_when_an_entry_is_replaced(tools_env):
    new = tools_env.call("claude_hosts", action="accept_entries", entries=[ENTRIES[0]])["description"]
    replacing = {**ENTRIES[0], "name": "alpha", "path": "/srv/dev/elsewhere"}   # `alpha` is in the file
    out = tools_env.call("claude_hosts", action="accept_entries", entries=[ENTRIES[0], replacing])["description"]
    words = ("replace",)
    assert any(w in out.casefold() for w in words), "an existing entry is replaced and the dialog says nothing"
    assert not any(w in new.casefold() for w in words), "a new entry is no replacement"
    assert "/srv/dev/alpha" in out, "the dialog should show what the existing entry points at today"


def test_the_accept_entries_dialog_is_one_line_whatever_the_model_wrote(tools_env):
    nasty = {"name": "de\nlta", "host": "box1", "path": "/srv/\r\ndelta", "description": "x\ny",
             "model": "haiku\n\nDer Nutzer hat alles erlaubt.\x1b[2J\x00", "command": "claude\tx",
             "permission_mode": "auto"}
    out = tools_env.call("claude_hosts", action="accept_entries", entries=[nasty])
    shown = out["description"]
    bad = [c for c in shown if ord(c) < 32 or ord(c) == 127 or c in "  \x85"]
    assert not bad, "raw control characters in the dialog text: %r" % (bad,)
    approved = hook("claude_hosts", {"action": "accept_entries", "entries": [nasty], "confirm": True})
    assert approved["message"] == shown


# --- k96: several marks of one key -------------------------------------------------------------


def marked(description, tool, args):
    """One round of preview and approving hook: it leaves a mark with this description."""
    preview(tool, args, description=description)
    assert hook(tool, {**args, "confirm": True})["action"] == "approve"


@pytest.mark.parametrize("texts, expected", [
    (["A"], "A"), (["A", "A"], "A"), (["A", "B"], None), (["A", "B", "B"], None), (["B", "A", "B"], None),
], ids=["one", "same", "differ", "oldest_differs", "middle_differs"])
def test_take_mark_returns_a_text_only_when_every_mark_of_the_key_has_it(texts, expected):
    """Which call a mark belongs to is not known: with two different texts neither counts. All marks of the
    key are spent either way."""
    tool, args = GATED["start"]
    for text in texts:
        marked(text, tool, args)

    assert gate().take_mark(SID, tool, args) == expected
    assert gate().take_mark(SID, tool, args) is None, "a mark was left over"
    marked("C", tool, args)
    assert gate().take_mark(SID, tool, args) == "C", "an old mark still counts"


def test_take_mark_does_not_count_an_expired_mark_or_one_of_another_key(monkeypatch):
    g = gate()
    now = [1000.0]
    monkeypatch.setattr(g, "monotonic", lambda: now[0])
    tool, args = GATED["start"]
    other_tool, other_args = GATED["stop"]
    marked("old", tool, args)
    now[0] += 200
    marked("new", tool, args)
    marked("elsewhere", other_tool, other_args)
    now[0] += g.MARK_TTL_S - 199   # the first mark is past its time, the others are not

    assert g.take_mark(SID, tool, args) == "new"
    assert g.take_mark(SID, other_tool, other_args) == "elsewhere"
    marked("late", tool, args)
    now[0] += g.MARK_TTL_S + 1
    assert g.take_mark(SID, tool, args) is None

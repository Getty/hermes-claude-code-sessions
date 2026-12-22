"""The confirmation gate (k50; docs/architecture.md 11, docs/hermes-interfaces.md 8c).

The yes to a confirmation-requiring action (`claude_hosts` add/accept_entries, `claude_sessions`
start/stop/remove) is Hermes' own approval dialog, not the model's `confirm: true`:

1. A call without `confirm` that answers `confirm_needed` leaves a preview: its description, under
   the key (session_id, tool, canonical arguments). `store_preview`.
2. A call with `confirm` passes `pre_tool_call` first. Without a matching preview the hook blocks it;
   with one it takes the preview (one approval per preview), leaves an approval mark under the same
   key and returns `approve` with the preview's description, so Hermes asks the user and runs the
   handler only on a yes.
3. The handler acts on a confirmed call only when it takes such a mark (`take_mark`) and the
   description of what it would do now is still the approved one (`tools`); a call that never passed
   the hook (another plugin's `ctx.dispatch_tool`, a Hermes dispatcher that failed open) finds no
   mark, and a changed host state gives another description: both only describe again.

Previews and marks live in this process (hook and handler run on different threads of the same
process, 8c), behind one lock, expire (PREVIEW_TTL_S, MARK_TTL_S) and are bounded (MAX_KEPT each).
The hook runs no ssh and touches no file. Anything it cannot check ends as `block`.
"""
from __future__ import annotations

import copy
import json
import logging
import secrets
import threading
import time
import unicodedata
from typing import Any

from .hermes_host import PLUGIN_ID

log = logging.getLogger(__name__)

PLUGIN = PLUGIN_ID  # the first part of every approval rule_key (k129: follows the id)
CONFIRMING = {"claude_hosts": frozenset({"add", "accept_entries"}),
              "claude_sessions": frozenset({"start", "stop", "remove"})}
PREVIEW_TTL_S = 30 * 60
# The time from the hook's approve to the handler is the user's answer in the dialog: Hermes waits
# approvals.timeout (default 300 s) and blocks after it. A mark outlives that by a minute; a user who
# raised approvals.timeout and answers later gets a new confirm_needed, never an unapproved action.
MARK_TTL_S = 300 + 60
MAX_KEPT = 256  # previews, and marks, per process; the oldest go first
monotonic = time.monotonic  # the clock; the tests replace it

BLOCK_NO_PREVIEW = ("confirm without a matching preview: first call without confirm and show the user the "
                    "description from confirm_needed, then call with confirm: true and exactly the same arguments. "
                    "Hermes then asks the user itself; do not ask in the chat as well. If the action needs no yes, "
                    "the call without confirm already runs it.")
BLOCK_UNCHECKABLE = "confirm could not be checked (%s); nothing was run."

_lock = threading.Lock()
_previews: dict[tuple, tuple[float, str, str]] = {}   # key -> (expires, description, nonce)
_marks: dict[tuple, tuple[float, str]] = {}          # (key, nonce) -> (expires, approved description)


class _Uncheckable(Exception):
    pass


def reset() -> None:
    """Forget every preview and every mark."""
    with _lock:
        _previews.clear()
        _marks.clear()


def gated(tool_name: str, args: Any) -> bool:
    """Whether `args` name an action of `tool_name` that needs confirmation."""
    if not isinstance(args, dict) or not isinstance(args.get("action"), str):
        return False
    return args["action"] in CONFIRMING.get(tool_name, ())


def requested(value: Any) -> bool:
    """Whether a `confirm` value asks for confirmation. The hook may see the model's arguments before
    Hermes repairs their types (8c): every value but missing, None, False and "false" counts, so
    nothing that becomes True for the handler passes the hook as 'no confirm'."""
    if value is None or value is False:
        return False
    return not (isinstance(value, str) and value.strip().lower() == "false")


def dialog_text(text: str) -> str:
    """`text` as one line for the approval dialog: control, format and line/paragraph separator
    characters (model-supplied names, paths, a session name from the host) shown escaped, so nothing
    can break the line, fake a second message or steer the terminal."""
    def shown(c: str) -> str:
        if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp"):
            return "\\x%02x" % ord(c) if ord(c) < 0x100 else "\\u%04x" % ord(c)
        return c
    return "".join(shown(c) for c in str(text))


def _canonical(tool_name: str, args: dict) -> str:
    """The arguments as one text: Hermes' own type repair (the one the handler gets), without
    `confirm` and `mcp_servers`, without None and "" values, keys sorted."""
    try:
        from tools.arg_coercion import coerce_tool_args  # Hermes' core
    except ImportError as exc:
        raise _Uncheckable("Hermes' type repair is missing: %s" % exc) from None
    try:
        fixed = coerce_tool_args(tool_name, copy.deepcopy(args))
        if not isinstance(fixed, dict):
            raise _Uncheckable("the arguments are not an object")
        kept = {k: v for k, v in fixed.items()
                if k not in ("confirm", "mcp_servers") and v is not None and v != ""}
        return json.dumps(kept, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except _Uncheckable:
        raise
    except Exception as exc:
        raise _Uncheckable("%s: %s" % (type(exc).__name__, exc)) from None


def _key(session_id: Any, tool_name: str, args: dict) -> tuple:
    return (session_id or "", tool_name, _canonical(tool_name, args))


def _prune(store: dict, now: float, expires) -> None:
    """Drop what expired, then the oldest beyond MAX_KEPT - 1 (room for one more). Under _lock."""
    for k in [k for k, v in store.items() if expires(v) <= now]:
        del store[k]
    while len(store) >= MAX_KEPT:
        del store[next(iter(store))]


def store_preview(session_id: Any, tool_name: str, args: dict, description: str) -> None:
    """What a handler calls when it answers `confirm_needed`: the description its confirming call
    will show. A newer preview for the same key replaces the older one."""
    try:
        key = _key(session_id, tool_name, args)
    except _Uncheckable:
        log.warning("claude_code_sessions: no preview stored for %s; a confirm will be blocked", tool_name,
                    exc_info=True)
        return
    now = monotonic()
    with _lock:
        _previews.pop(key, None)
        _prune(_previews, now, lambda v: v[0])
        _previews[key] = (now + PREVIEW_TTL_S, description, secrets.token_hex(8))


def take_mark(session_id: Any, tool_name: str, args: dict) -> str | None:
    """Spend the approval marks the hook left for exactly these arguments in this conversation; the
    description (what the dialog showed) when all unexpired ones carry the same, else None: which call a
    mark belongs to is not known (k96). Every mark of the key goes: one left by a denied or unanswered
    round must not serve a later call."""
    try:
        key = _key(session_id, tool_name, args)
    except _Uncheckable:
        return None
    now = monotonic()
    texts = set()
    with _lock:
        for mark, (expires, description) in list(_marks.items()):
            if mark[0] == key:
                del _marks[mark]
                if expires > now:
                    texts.add(description)
    return texts.pop() if len(texts) == 1 else None


def pre_tool_call(tool_name: str = "", args: Any = None, session_id: Any = "", tool_call_id: Any = "", **_) -> dict | None:
    """Hermes' `pre_tool_call` hook (registered in `__init__.register`)."""
    if not gated(tool_name, args) or not requested(args.get("confirm")):
        return None
    try:
        key = _key(session_id, tool_name, args)
    except _Uncheckable as exc:
        return {"action": "block", "message": BLOCK_UNCHECKABLE % exc}
    now = monotonic()
    with _lock:
        found = _previews.pop(key, None)
        if found is None or found[0] <= now:
            found = None
        else:
            _prune(_marks, now, lambda v: v[0])
            _marks[(key, found[2])] = (now + MARK_TTL_S, found[1])
    if found is None:
        return {"action": "block", "message": BLOCK_NO_PREVIEW}
    _, description, nonce = found
    # The tool_call_id is not unique at the pin (empty, call_0 every turn); the nonce of the preview
    # keeps an "always" from ever matching a later call (8c).
    rule_key = ":".join((PLUGIN, tool_name, str(args.get("action")), str(tool_call_id or ""), nonce))
    return {"action": "approve", "message": description, "rule_key": rule_key}

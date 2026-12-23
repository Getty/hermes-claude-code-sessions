"""Whether a host is this machine, so that its reads need no ssh (docs/architecture.md 6.9, card k138).

On Windows every ssh start can flash a console window, and a machine that is its own host (`localhost`) was asked
over ssh all day. `reading(remote)` gives the Remote for a recurring read (the listing, the spool, a transcript,
the home, the real folders, `claude logs`): without ssh once it is proven that ssh ends on this machine, as this
user, with the same Claude Code; else the Remote as it came. Whatever changes something uses the Remote as it
came: `reading` is asked for by the watcher, the overview, `claude_sessions status` and the page's transcript only.

The name proves nothing: `localhost` can be a container's port, another user or a tunnel by the ssh
configuration. So the same script runs both ways and its facts are compared (`_FACTS`, `_differs`): a random file
written here, user, home, the `claude` found, CLAUDE* variables, boot and namespaces (Windows: computer and
profile), and the sessions `claude agents` lists. Anything unequal, failed or unknown stays with ssh.

A proof runs on a thread of its own; until it is there, ssh is used. It holds for `PROOF_S` and for one
`ssh_command` and registry record; a failed one is tried again after `RETRY_S`. All module copies of the process
share it. What it cannot see: other variables a login over ssh sets (PAM, sshd's SetEnv, LANG) and a change of the
ssh configuration within the hour. Hence the watcher's second check: a session only the local list lacks is asked
for over ssh, and `disprove` ends the reading without ssh for good.
"""
from __future__ import annotations

import functools
import logging
import os
import secrets
import threading
import time
from dataclasses import replace
from pathlib import Path

from . import remote as _remote
from . import sessions
from .attach import backend_os
from .hermes_host import process_wide
from .permissions import HOOK_DIR
from .remote import Remote

log = logging.getLogger(__name__)

ALIASES = ("localhost", "127.0.0.1")
PROOF_S = 3600      # a proof is not used longer
RENEW_AHEAD_S = 120  # it is renewed this long before that
RETRY_S = 300       # after a failed one
TURNS = 5           # listings compared at most, by turns without and over ssh
FACTS_TIMEOUT_S = 20

# $1 = the random file below the home, $2 = the host's os. Each fact closed by a NUL, in the order of _NAMES.
# The namespaces are told by what only a namespace of its own changes: the id of the root mount, and when process 1
# started. (Hermes' install scan rates reading the namespace links themselves as high.)
# A variable whose name begins with CLAUDE is told by its name and a checksum, since it can hold a token.
_FACTS = r"""
if [ "$2" = windows ]; then b=$COMPUTERNAME n=$USERPROFILE
elif b=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null); then
  i=$(awk '$5 == "/" {i = $1} END {print i}' /proc/self/mountinfo)
  s=$(sed 's/.*) //' /proc/1/stat | cut -d ' ' -f 20)
  n=${i:+${s:+$i $s}}
else b=$(sysctl -n kern.bootsessionuuid 2>/dev/null) n=none
fi
c=$(for v in "${!CLAUDE@}"; do printf '%s ' "$v"; printf '%s' "${!v}" | cksum; done)
l=$(claude agents --json </dev/null); r=$?
printf '%s\0' "$(cat "$HOME/$1" 2>/dev/null)" "$(id -u)" "$HOME" "$(command -v claude)" "$CLAUDE_CONFIG_DIR" \
  "$c" "$b" "$n" "$r" "$l"
"""
_NAMES = ("the random file", "the user", "the home", "the claude found", "CLAUDE_CONFIG_DIR", "the CLAUDE variables",
          "the machine", "the namespace or profile")
_MAY_BE_EMPTY = ("CLAUDE_CONFIG_DIR", "the CLAUDE variables")

# (alias, ssh words, os, bash) -> {"ok", "until", "due", "running", "ended", "why"}; builtins only (process_wide)
_proofs: dict[tuple, dict] = process_wide("here_proofs", dict)
_lock = process_wide("here_lock", threading.Lock)
_clock = time.monotonic


def _spawn(fn) -> None:
    threading.Thread(target=fn, name="claude_code_sessions-here", daemon=True).start()


def reading(remote: Remote) -> Remote:
    """`remote` for a recurring read: without ssh while the proof holds, else as it is. Never waits; starts the
    proof when one is due."""
    if getattr(remote, "host", None) not in ALIASES or remote.os != backend_os():
        return remote
    key = (remote.host, tuple(remote.ssh), remote.os, remote.bash)
    now = _clock()
    with _lock:
        proof = _proofs.setdefault(key, {"ok": False, "until": now, "due": now, "running": False, "ended": False,
                                         "why": None})
        start = now >= proof["due"] and not proof["running"] and not proof["ended"]
        if start:
            proof["running"] = True
        ok = proof["ok"] and now < proof["until"]
    if start:
        try:
            _spawn(functools.partial(_prove, key, replace(remote, local=None, together=None, deadline=None)))
        except RuntimeError:  # no thread to be had (the process ends)
            with _lock:
                proof["running"] = False
    return replace(remote, local=functools.partial(_suspend, key)) if ok else remote


def _prove(key: tuple, remote: Remote) -> None:
    try:
        why = _differs(remote)
    except Exception as exc:  # any failure: not proven
        why = str(exc) or type(exc).__name__
    now = _clock()
    with _lock:
        proof = _proofs.get(key)
        if proof is None:  # reset
            return
        proof["running"] = False
        if proof["ended"]:
            return
        said = proof["why"]
        ok = why is None
        proof.update(ok=ok, why=why or "", until=now + PROOF_S if ok else now,
                     due=now + (PROOF_S - RENEW_AHEAD_S if ok else RETRY_S))
    if said == (why or ""):
        return
    if ok:
        log.info("claude_code_sessions: %s is this machine: its sessions and requests are read without ssh",
                 remote.host)
    else:
        log.info("claude_code_sessions: %s is read over ssh, not proven to be this machine: %.300s", remote.host, why)


def _suspend(key: tuple, why: str) -> None:
    """A read without ssh hung or did not start: ssh is used until the next proof."""
    with _lock:
        proof = _proofs.get(key)
        if proof is None or proof["ended"] or not proof["ok"]:
            return
        proof.update(ok=False, due=_clock() + RETRY_S, why=why)
    log.warning("claude_code_sessions: %s is read over ssh for now, a read without it failed: %.300s", key[0], why)


def disprove(remote: Remote, why: str) -> None:
    """ssh shows what the reading without it lacks: this process uses ssh for this host from now on."""
    with _lock:
        proof = _proofs.get((remote.host, tuple(remote.ssh), remote.os, remote.bash))
        if proof is None or proof["ended"]:
            return
        proof.update(ok=False, ended=True, why=why)
    log.warning("claude_code_sessions: %s is read over ssh from now on: %.300s", remote.host, why)


def _differs(remote: Remote) -> str | None:
    """Why `remote` is not proven to be this machine; None when it is."""
    folder = HOOK_DIR.removeprefix("~/")
    name = "%s/.here-%s" % (folder, secrets.token_hex(8))
    home = _remote.local_home(remote.os)
    if not home or not Path(home, folder).is_dir():
        return "the plugin's folder %s is not on this machine" % HOOK_DIR
    secret, path = secrets.token_hex(16), Path(home, name)
    try:
        with open(path, "x", encoding="ascii", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write(secret)
        return _compare(remote, name, secret)
    finally:
        path.unlink(missing_ok=True)


def _compare(remote: Remote, name: str, secret: str) -> str | None:
    """Ask by turns without and over ssh until two answers in a row list the same sessions: one may start or end
    between two answers, but a list that always lacks one never gets there. Every other fact must be equal at once."""
    here = replace(remote, local=lambda why: None)
    before = None
    for turn in range(TURNS):
        facts, listed = _facts(remote if turn % 2 else here, name)
        if facts[0] != secret:
            return "the random file is not there %s" % ("over ssh" if turn % 2 else "without ssh")
        if before is not None:
            wrong = [what for what, one, other in zip(_NAMES, facts, before[0]) if one != other]
            if wrong:
                return "not the same over ssh: " + ", ".join(wrong)
            if listed == before[1]:
                if not listed and remote.os == "windows":
                    return "no session to compare yet"
                return None
        before = facts, listed
    return "not the same sessions over ssh"


def _facts(remote: Remote, name: str) -> tuple[list[str], set[tuple]]:
    done = _remote.run(remote, ["bash", "-c", _FACTS, "_", name, remote.os], timeout=FACTS_TIMEOUT_S)
    *facts, rc, listing, _end = done.out.split("\0") if done.out.count("\0") == len(_NAMES) + 2 else ("", "", "")
    if done.rc != 0 or len(facts) != len(_NAMES):
        raise ValueError("no facts (exit %d): %s" % (done.rc, done.err.strip()))
    missing = [what for what, fact in zip(_NAMES[1:], facts[1:]) if not fact.strip() and what not in _MAY_BE_EMPTY]
    if rc != "0":
        missing.append("the list of sessions")
    if missing:
        raise ValueError("unknown: " + ", ".join(missing))
    # with the pid and whether a status is known: an environment in which Claude Code sees less shows here
    return facts, {(i.id, i.session_id, i.pid, i.status is None) for i in sessions.parse_agents(listing)}


def reset() -> None:
    """Forget every proof (tests)."""
    with _lock:
        _proofs.clear()

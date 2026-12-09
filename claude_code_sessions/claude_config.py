"""The trust and project-MCP answers of Claude Code on a host (card k68).

A `--bg` session refuses to start in a folder that was never trusted, and halts on the dialog for
the project's MCP servers (`.mcp.json`). Neither has a flag. After the user's yes the plugin gives
the answers the dialogs would record:

- trust: `projects[<folder>].hasTrustDialogAccepted` in `~/.claude.json` (the Claude Code docs,
  "Trust without a dialog"). Running Claude Code processes write that file too, through a temp
  file and a rename under the lock directory `~/.claude.json.lock` (mkdir); so does this module,
  and it changes only that one key.
- MCP: `enabledMcpjsonServers` / `disabledMcpjsonServers` in the folder's
  `.claude/settings.local.json`, where the dialog records the choice.

The host only locks, reads and renames; the JSON is changed here, in Python (no python or jq
assumed on the host). Every script is a constant `bash -c '<script>' _ arg...` through `run`:
values reach it as arguments, file contents over stdin.
"""
from __future__ import annotations

import copy
import json
import re

from .paths import is_drive_path, norm_windows
from .remote import Remote, run
from .sessions import SessionError

TRUST_KEY = "hasTrustDialogAccepted"
ENABLED = "enabledMcpjsonServers"
DISABLED = "disabledMcpjsonServers"

# A `claude mcp list` line: "<name>: <command or url> - <status>" (the status after the last
# " - "). Only the name of a server whose status is "Pending approval" leaves this module; the
# rest of the line can carry personal paths.
_MCP_LINE = re.compile(r"(\S+?): .* - (.*)")
_PENDING = re.compile(r"\W*Pending approval\b")

_LOCKED_RC = 4   # the lock was not free within the wait
_NO_FILE_RC = 3  # locked (or not), but there is no file

# The file Claude Code keeps its global state in, and its lock directory.
_CONFIG = r"""
f=$HOME/.claude.json; l=$f.lock
case $f in /*) ;; *) echo "HOME is not an absolute path: $HOME" >&2; exit 1 ;; esac
"""

# Takes the lock (waits up to about 5 s; a lock older than a minute is stale: Claude Code's own
# lock is refreshed every few seconds) and prints the file. Exit 0: locked, file printed; 3:
# locked, no file; 4: the lock stayed taken; anything else: not locked (a failed read gives the
# lock back itself).
_LOCK_READ = _CONFIG + r"""
i=0
until mkdir "$l" 2>/dev/null; do
  i=$((i+1))
  if [ "$i" -ge 50 ]; then echo "$l stays locked" >&2; exit 4; fi
  if [ -n "$(find "$l" -prune -mmin +1 2>/dev/null)" ]; then rmdir "$l" 2>/dev/null; fi
  sleep 0.1
done
[ -e "$f" ] || exit 3
cat -- "$f" || { rmdir "$l"; exit 1; }
"""

# stdin = the new content. A temp file next to the file, with the file's mode (cp -p), renamed
# over it. The lock is the caller's.
_WRITE = _CONFIG + r"""
umask 077
t=$f.tmp.hccs.$$
if [ -e "$f" ]; then cp -p -- "$f" "$t" || { rm -f "$t"; exit 1; }; fi
cat >"$t" && mv -f -- "$t" "$f" || { rm -f "$t"; exit 1; }
"""

# Gives the lock back and prints the file as it is now (exit 3: no file).
_UNLOCK_READ = _CONFIG + r"""
rmdir "$l" 2>/dev/null
[ -e "$f" ] || exit 3
cat -- "$f"
"""

_READ = _CONFIG + r"""
[ -e "$f" ] || exit 3
cat -- "$f"
"""

# $1 = folder. `claude mcp list` there, only when the folder has a .mcp.json (project MCP servers
# come only from there); exit 3 without one or without the folder.
_MCP_LIST = r"""
cd -- "$1" 2>/dev/null && [ -f .mcp.json ] || exit 3
exec claude mcp list
"""

# $1 = folder. Prints the folder's .claude/settings.local.json; exit 3 when there is none.
_SETTINGS_READ = r"""
s=$1/.claude/settings.local.json
[ -e "$s" ] || exit 3
cat -- "$s"
"""

# $1 = folder, stdin = the new content: temp file in .claude/ (mode of the old file), renamed.
_SETTINGS_WRITE = r"""
[ -d "$1" ] || { echo "no folder $1" >&2; exit 1; }
d=$1/.claude; s=$d/settings.local.json; t=$d/.settings.local.json.tmp.hccs.$$
mkdir -p -- "$d" || exit 1
if [ -e "$s" ]; then cp -p -- "$s" "$t" || { rm -f "$t"; exit 1; }; fi
cat >"$t" && mv -f -- "$t" "$s" || { rm -f "$t"; exit 1; }
"""


class ConfigError(SessionError):
    """Claude Code's configuration on the host could not be read or changed."""


# --- pure ------------------------------------------------------------------------------------


def parse_pending_mcp(text: str) -> list[str]:
    """The names of the project MCP servers `claude mcp list` shows as waiting for approval."""
    names = []
    for line in text.splitlines():
        found = _MCP_LINE.fullmatch(line.strip())
        if found and _PENDING.match(found.group(2)) and found.group(1) not in names:
            names.append(found.group(1))
    return names


def _norm(path: str) -> str:
    """A key or folder in one spelling: a drive path (`C:\\...`, `c:/...`) as `C:/...`, the form of
    the keys Claude Code writes on Windows; any other path without its trailing slash."""
    if is_drive_path(path):
        try:
            return norm_windows(path)
        except ValueError:
            pass
    return path.rstrip("/") or "/"


def trusted_in(config: dict, path: str) -> bool:
    """True when the folder or one of its ancestors has `hasTrustDialogAccepted: true`. A drive path
    and a drive key are compared as `C:/...`; only the drive letter ignores case."""
    projects = config.get("projects") if isinstance(config, dict) else None
    if not isinstance(projects, dict):
        return False
    path = _norm(path)
    for key, project in projects.items():
        if not isinstance(project, dict) or project.get(TRUST_KEY) is not True:
            continue
        key = _norm(key)
        if path == key or path.startswith(key if key.endswith("/") else key + "/"):
            return True
    return False


def with_trust(config: dict, path: str) -> dict:
    """A copy of `config` with `projects[path].hasTrustDialogAccepted = true`; nothing else changes.
    A drive path is keyed `C:/...`."""
    if is_drive_path(path):
        path = norm_windows(path)
    out = dict(config)
    projects = dict(out.get("projects") or {})
    projects[path] = {**(projects.get(path) or {}), TRUST_KEY: True}
    out["projects"] = projects
    return out


def merge_mcp_choice(settings: dict, enable: list[str], disable: list[str]) -> dict:
    """A copy of `settings` with `enable` added to enabledMcpjsonServers and `disable` to
    disabledMcpjsonServers; a name is taken out of the other list. Other keys stay."""
    out = copy.deepcopy(settings)
    for key, add, other in ((ENABLED, enable, disable), (DISABLED, disable, enable)):
        old = out.get(key, [])
        if not isinstance(old, list):
            raise ConfigError("%s in settings.local.json is not a list: %r" % (key, old))
        merged = [n for n in old if n not in other]
        merged += [n for n in dict.fromkeys(add) if n not in merged]
        if merged or key in out:
            out[key] = merged
    return out


# --- on the host -----------------------------------------------------------------------------


def _bash(remote: Remote, script: str, *args: str, stdin: str | None = None, timeout: float = 30):
    return run(remote, ["bash", "-c", script, "_", *args], stdin=stdin, timeout=timeout)


def _failed(remote: Remote, what: str, done) -> ConfigError:
    return ConfigError("%s on %s failed (exit %d): %s" % (what, remote.host, done.rc,
                                                         (done.err or done.out).strip()))


def _object(remote: Remote, what: str, text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ConfigError("%s on %s is not JSON (%s); left as it is" % (what, remote.host, exc)) from None
    if not isinstance(data, dict):
        raise ConfigError("%s on %s is not a JSON object; left as it is" % (what, remote.host))
    return data


def _dump(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


def _config(remote: Remote, done) -> dict:
    """The parsed `~/.claude.json` of a read script's result ({} without a file)."""
    if done.rc == _NO_FILE_RC:
        return {}
    if done.rc != 0:
        raise _failed(remote, "reading ~/.claude.json", done)
    return _object(remote, "~/.claude.json", done.out)


def pending_mcp_servers(remote: Remote, path: str) -> list[str]:
    """The project MCP servers of the folder that wait for approval (`claude mcp list` there); []
    without a .mcp.json in the folder, and then `claude` is not run."""
    done = _bash(remote, _MCP_LIST, path, timeout=90)
    if done.rc == _NO_FILE_RC:
        return []
    if done.rc != 0:
        raise SessionError("claude mcp list in %s failed on %s: %s"
                           % (path, remote.host, (done.err or done.out).strip()))
    return parse_pending_mcp(done.out)


def is_trusted(remote: Remote, path: str) -> bool:
    """Whether Claude Code on the host trusts the folder (read without the lock)."""
    return trusted_in(_config(remote, _bash(remote, _READ)), path)


def trust_folder(remote: Remote, path: str) -> None:
    """Trust exactly this folder: under the lock, read, set the one key, write, give the lock back,
    and check the key is there. A Claude Code process that wrote its own stale copy at the same
    moment is answered with one more try."""
    for _attempt in range(2):
        done = _bash(remote, _LOCK_READ)
        if done.rc not in (0, _NO_FILE_RC):
            raise _failed(remote, "locking ~/.claude.json", done)
        try:
            config = _config(remote, done)
            written = _bash(remote, _WRITE, stdin=_dump(with_trust(config, path)))
            if written.rc != 0:
                raise _failed(remote, "writing ~/.claude.json", written)
        finally:
            after = _bash(remote, _UNLOCK_READ)
        if trusted_in(_config(remote, after), path):
            return
    raise ConfigError("the trust of %s did not stay in ~/.claude.json on %s" % (path, remote.host))


def record_mcp_choice(remote: Remote, path: str, enable: list[str], disable: list[str]) -> None:
    """Record the answer of the MCP dialog in the folder's .claude/settings.local.json, merged,
    atomic."""
    done = _bash(remote, _SETTINGS_READ, path)
    if done.rc == _NO_FILE_RC:
        settings = {}
    elif done.rc != 0:
        raise _failed(remote, "reading %s/.claude/settings.local.json" % path, done)
    else:
        settings = _object(remote, "%s/.claude/settings.local.json" % path, done.out)
    merged = merge_mcp_choice(settings, list(enable), list(disable))
    written = _bash(remote, _SETTINGS_WRITE, path, stdin=_dump(merged) + "\n")
    if written.rc != 0:
        raise _failed(remote, "writing %s/.claude/settings.local.json" % path, written)

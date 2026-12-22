"""The trust and project-MCP answers of Claude Code on a host (card k68).

A `--bg` session refuses to start in a folder that was never trusted, and halts on the dialog for
the project's MCP servers (`.mcp.json`, the folder's own or a parent's). Neither has a flag. After
the user's yes the plugin gives the answers the dialogs would record:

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
import dataclasses
import json
import re
import unicodedata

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
_CONTROL_RC = 5  # a control character in a real path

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

# $1 = folder. Four lines, each empty when there is none, then the file (exit 3: no file):
# 1. the real path of the folder (empty: no such folder);
# 2. the root of the git repository it lies in: the nearest real parent (or itself) with a `.git`;
# 3. for a git worktree (`.git` is a file) the root of its main repository, only when the git directory
#    the file names lies in that repository's own `.git/worktrees/` and names this worktree back: a
#    copied `.git` file, or a made-up one with a git directory elsewhere, counts nothing.
# 4. the real path of the home folder.
# `pwd -W` is Git-Bash's `C:/...` spelling; elsewhere it fails and `pwd -P` answers. Exit 5: the real
# path of the folder or the home holds a control character (looked for in $PWD: `$(...)` would drop a
# line break at the end).
_TRUST_READ = _CONFIG + r"""
here() { pwd -W 2>/dev/null || pwd -P; }
plain() { case $PWD in *[[:cntrl:]]*) return 1 ;; esac; }
home=$(cd -P -- "$HOME" 2>/dev/null || exit 0; plain || exit 5; here) || exit 5
real=; root=; main=
if cd -P -- "$1" 2>/dev/null; then
  plain || exit 5
  real=$(here)
  d=$(pwd -P)
  until [ -e "${d%/}/.git" ]; do
    up=$(dirname "$d")
    [ "$up" != "$d" ] || { d=; break; }
    d=$up
  done
  if [ -n "$d" ]; then
    cd -P -- "$d" && root=$(here)
    if [ -f .git ]; then
      IFS= read -r g <.git
      main=$(
        cd -P -- "${g#gitdir: }" && [ -f commondir ] && [ -f gitdir ] || exit
        [ "$(cd -P -- "$(dirname "$(cat gitdir)")" && pwd -P)" = "$d" ] || exit
        own=$(dirname "$(pwd -P)")
        cd -P -- "$(cat commondir)" && [ "$own" = "$(pwd -P)/worktrees" ] || exit
        [ "$(basename "$(pwd -P)")" = .git ] && cd .. && plain && here
      ) 2>/dev/null
    fi
  fi
fi
printf '%s\n' "$real" "$root" "$main" "$home"
[ -e "$f" ] || exit 3
cat -- "$f"
"""

# $1 = folder. `claude mcp list` there, only when the folder or one of its real parents has a
# .mcp.json (project MCP servers come only from there; Claude Code looks past the git root and the
# home folder); exit 3 without one or without the folder. The walk goes over `pwd -P`, so it is
# absolute on Git-Bash too (`/c/...`) and ends where dirname changes nothing.
_MCP_LIST = r"""
cd -- "$1" 2>/dev/null || exit 3
d=$(pwd -P)
until [ -f "${d%/}/.mcp.json" ]; do
  up=$(dirname "$d")
  [ "$up" != "$d" ] || exit 3
  d=$up
done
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


class HomeFolderError(ConfigError):
    """The folder is, through a link, the home folder or one above it: never trusted, no start there."""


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


def has_control(path: str) -> bool:
    """True when `path` holds a control character or a Unicode line or paragraph separator."""
    return any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in path)


def same_folder(a: str, b: str, *, windows: bool) -> bool:
    """Whether two paths are one spelling of the same folder; on Windows without regard to case."""
    a, b = _norm(a), _norm(b)
    return a.casefold() == b.casefold() if windows else a == b


def trusted_in(config: dict, path: str, root: str | None = None, main: str | None = None) -> bool:
    """True when `hasTrustDialogAccepted: true` of the folder or an ancestor reaches the folder. Inside a
    git repository (`root`) only the keys from the folder up to the root do, and for a worktree the key
    of its main repository's root (`main`); without one any ancestor's (seen with 2.1.355, k149). A
    drive path and a drive key are compared as `C:/...`; only the drive letter ignores case."""
    projects = config.get("projects") if isinstance(config, dict) else None
    if not isinstance(projects, dict):
        return False
    path = _norm(path)
    for key, project in projects.items():
        if not isinstance(project, dict) or project.get(TRUST_KEY) is not True:
            continue
        key = _norm(key)
        if _covers(key, path) and (not root or _covers(_norm(root), key)):
            return True
        if main and key == _norm(main):
            return True
    return False


def _covers(folder: str, path: str) -> bool:
    """`path` is `folder` or lies below it; both in the spelling of _norm."""
    return path == folder or path.startswith(folder if folder.endswith("/") else folder + "/")


def _trusted_itself(config: dict, path: str) -> bool:
    """True when the folder has `hasTrustDialogAccepted: true` under its own key, not only an ancestor."""
    projects = config.get("projects")
    return isinstance(projects, dict) and any(
        _norm(key) == _norm(path) and isinstance(project, dict) and project.get(TRUST_KEY) is True
        for key, project in projects.items())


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
    """The project MCP servers of the folder that wait for approval (`claude mcp list` there),
    those of a parent folder's .mcp.json included; [] without a .mcp.json in the folder or a parent,
    and then `claude` is not run."""
    done = _bash(remote, _MCP_LIST, path, timeout=90)
    if done.rc == _NO_FILE_RC:
        return []
    if done.rc != 0:
        raise SessionError("claude mcp list in %s failed on %s: %s"
                           % (path, remote.host, (done.err or done.out).strip()))
    return parse_pending_mcp(done.out)


def _trust_state(remote: Remote, path: str) -> tuple[dict, str, str, str, str]:
    """(`~/.claude.json`, the folder's real path, its git root, a worktree's main root, the real home), in
    one call and without the lock; "" for a root there is none of. A folder that does not exist keeps its path.
    A control character in the folder's path or its real path is refused: it could forge a line of the
    question to the user, or of this answer."""
    if has_control(path):
        raise ConfigError("Der Pfad %r für %s enthält ein Steuerzeichen; er wird nicht verwendet."
                          % (path, remote.host))
    done = _bash(remote, _TRUST_READ, path)
    if done.rc == _CONTROL_RC:
        raise _control_in_real(remote, path)
    if done.rc not in (0, _NO_FILE_RC):
        raise _failed(remote, "reading ~/.claude.json", done)
    *folders, text = done.out.split("\n", 4)
    if remote.os == "windows":  # `/c/...` where `pwd -W` gave no `C:/...`
        try:
            folders = [norm_windows(folder) if folder else "" for folder in folders]
        except ValueError as exc:
            raise ConfigError("the trust of %s on %s cannot be looked up: %s" % (path, remote.host, exc)) from None
    real, root, main, home = folders
    if has_control(real):
        raise _control_in_real(remote, path)
    return _config(remote, dataclasses.replace(done, out=text)), real or path, root, main, home


def _control_in_real(remote: Remote, path: str) -> ConfigError:
    return ConfigError("Der echte Pfad des Ordners %s auf %s (oder der des Home-Verzeichnisses) enthält ein "
                       "Steuerzeichen; er wird nicht verwendet." % (path, remote.host))


def _refuse_home(remote: Remote, path: str, real: str, home: str) -> None:
    """A link to the home folder or above is refused: that trust would reach every project."""
    if home and _covers(_norm(real).casefold(), _norm(home).casefold()):
        raise HomeFolderError("%s on %s is the home folder or one above it (%s); it is not trusted"
                              % (path, remote.host, real))


def check_trust(remote: Remote, path: str) -> tuple[bool, str]:
    """(is_trusted, the folder's real path) for the question to the user: the real path is what the trust
    is recorded for. HomeFolderError for the home folder or one above it, also through a link."""
    config, real, root, main, home = _trust_state(remote, path)
    _refuse_home(remote, path, real, home)
    return trusted_in(config, real, root, main), real


def is_trusted(remote: Remote, path: str) -> bool:
    """Whether Claude Code on the host trusts the folder. Its real path counts: Claude Code looks up no
    key that is spelled through a symbolic link."""
    config, real, root, main, _ = _trust_state(remote, path)
    return trusted_in(config, real, root, main)


def trust_folder(remote: Remote, path: str, expect: str | None = None) -> None:
    """Trust exactly this folder: under the lock, read, set the one key, write, give the lock back,
    and check the key is there. A Claude Code process that wrote its own stale copy at the same
    moment is answered with one more try. The key is the folder's real path, the only one Claude Code
    looks up. `expect` is the real path the user was shown (check_trust): when the folder resolves
    elsewhere by now, nothing is written."""
    _, real, _, _, home = _trust_state(remote, path)
    if expect is not None and not same_folder(real, expect, windows=remote.os == "windows"):
        raise ConfigError("%s auf %s zeigt jetzt auf einen anderen Ordner; bitte erneut fragen (%s statt %s)."
                          % (path, remote.host, real, expect))
    _refuse_home(remote, path, real, home)
    path = real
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
        if _trusted_itself(_config(remote, after), path):
            return
    raise ConfigError("the trust of %s did not stay in ~/.claude.json on %s" % (path, remote.host))


def record_mcp_choice(remote: Remote, path: str, enable: list[str], disable: list[str]) -> None:
    """Record the answer of the MCP dialog in the folder's .claude/settings.local.json, merged,
    atomic; for `enable` also the folder's own trust where Claude Code needs it (_trust_for_enabled)."""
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
    if enable:
        _trust_for_enabled(remote, path)


def _trust_for_enabled(remote: Remote, path: str) -> None:
    """Outside a git repository Claude Code ignores enabledMcpjsonServers in a folder that only an
    ancestor's trust covers, and the session halts on the MCP dialog (seen with 2.1.355, k148): there
    the folder gets its own trust key. Its ancestor is trusted already, so this widens nothing. Inside
    a git repository nothing is written: the choice counts when the trust reaches the folder, and it
    does not reach into a nested repository, which would be a new trust the user was not asked for."""
    config, real, root, main, _ = _trust_state(remote, path)
    if not root and not _trusted_itself(config, real) and trusted_in(config, real, root, main):
        trust_folder(remote, path, expect=real)

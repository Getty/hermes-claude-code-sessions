"""Machine discovery: which Claude commands a host offers, which project folders it holds.

Every shell line goes through `remote.run` as an argv list. Where a script is needed it is a
constant `bash -c '<script>' _ arg...`: values reach it as arguments, never as interpolated text
(docs/architecture.md 7.1).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .registry import Host
from .remote import Remote, RemoteError, run

COMMAND_RE = re.compile(r"^claude_with_[a-z0-9_]+$")

HEAD_LINES = 20
PROBE_PROMPT = "antworte nur OK"
PROBE_TIMEOUT_S = 120

# Prints, one per line, those arguments that `command -v` finds.
_CONFIRM = 'for c in "$@"; do command -v -- "$c" >/dev/null 2>&1 && printf "%s\\n" "$c"; done; exit 0'

# $1 = root (a leading ~ is expanded here, on the machine), $2 = max depth, $3 = head lines.
# Output per project, each field closed by a NUL: directory, first lines of CLAUDE.md.
_SCAN = r"""
root=$1; depth=$2; lines=$3
case $root in
  "~") root=$HOME ;;
  "~/"*) root=$HOME/${root#"~/"} ;;
esac
case $root in /*) ;; *) exit 0 ;; esac
[ -d "$root" ] || exit 0
find "$root" -maxdepth "$((depth + 1))" -type f -name CLAUDE.md -print0 2>/dev/null |
while IFS= read -r -d '' f; do
  printf '%s\0' "${f%/CLAUDE.md}"
  head -n "$lines" -- "$f" 2>/dev/null | tr -d '\0'
  printf '\0'
done
exit 0
"""


@dataclass
class ProjectCandidate:
    path: str
    claude_md_head: str


def parse_compgen(text: str) -> list[str]:
    """The `claude_with_*` names of `compgen -c` output: strict pattern, sorted, no duplicates."""
    return sorted({line for line in text.splitlines() if COMMAND_RE.fullmatch(line)})


def parse_ack_doctor(text: str) -> dict[str, str]:
    """`wrapper:<name>` TAB `<status>` lines of ack-doctor; every other line is ignored."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        key, tab, status = line.partition("\t")
        if tab and key.startswith("wrapper:"):
            found[key[len("wrapper:"):]] = status.strip()
    return found


def _bash(remote: Remote, script: str, *args: str, timeout: float = 30):
    return run(remote, ["bash", "-c", script, "_", *args], timeout=timeout)


def discover_commands(remote: Remote) -> list[str]:
    """`claude` (if present) first, then the confirmed `claude_with_*` starters, sorted."""
    candidates: set[str] = set()

    doctor = _bash(remote, 'command -v ack-doctor >/dev/null 2>&1 && exec ack-doctor; exit 0')
    if doctor.rc == 0:
        candidates.update(n for n in parse_ack_doctor(doctor.out) if COMMAND_RE.fullmatch(n))

    compgen = _bash(remote, "compgen -c claude_with_; exit 0")
    candidates.update(parse_compgen(compgen.out))

    ordered = ["claude", *sorted(candidates)]
    confirmed = set(_bash(remote, _CONFIRM, *ordered).out.splitlines())
    return [c for c in ordered if c in confirmed]


def scan_projects(remote: Remote, roots: list[str], max_depth: int = 3) -> list[ProjectCandidate]:
    """Folders with a CLAUDE.md up to `max_depth` levels below each root (a leading `~` is
    expanded on the machine); a missing root is skipped. Paths come back absolute."""
    seen: dict[str, ProjectCandidate] = {}
    for root in roots:
        out = _bash(remote, _SCAN, root, str(int(max_depth)), str(HEAD_LINES), timeout=120).out
        parts = out.split("\0")
        for i in range(0, len(parts) - 1, 2):
            path, head = parts[i], parts[i + 1]
            seen.setdefault(path, ProjectCandidate(path=path, claude_md_head=head))
    return list(seen.values())


def find_project(remotes: list[tuple[Host, Remote]], name: str) -> list[tuple[str, str]]:
    """`(alias, path)` of every folder called `name` with a CLAUDE.md under the search roots.

    `name` comes from the model: a single folder name only, else ValueError. It is compared as
    plain text afterwards, never used as a pattern or in a shell line."""
    if (not isinstance(name, str) or name in ("", ".", "..")
            or any(c in name for c in "/\\\0\n")):
        raise ValueError("project name must be a single folder name, got %r" % (name,))
    found: list[tuple[str, str]] = []
    for host, remote in remotes:
        for cand in scan_projects(remote, host.search_roots):
            if cand.path.rsplit("/", 1)[-1] == name:
                found.append((host.alias, cand.path))
    return found


def probe_messenger(remote: Remote, command: str) -> bool:
    """Does `<command> -p --model haiku "antworte nur OK"` exit 0? Only `claude` and names
    matching COMMAND_RE are run at all."""
    if command != "claude" and not COMMAND_RE.fullmatch(command):
        return False
    try:
        done = run(remote, [command, "-p", "--model", "haiku", PROBE_PROMPT],
                   timeout=PROBE_TIMEOUT_S)
    except RemoteError as exc:
        if exc.reason == "timeout":
            return False
        raise
    return done.rc == 0

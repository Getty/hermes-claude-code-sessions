"""Machine discovery: which Claude commands a host offers, which project folders it holds.

Every shell line goes through `remote.run` as an argv list. Where a script is needed it is a
constant `bash -c '<script>' _ arg...`: values reach it as arguments, never as interpolated text
(docs/architecture.md 7.1).
"""
from __future__ import annotations

import dataclasses
import ntpath
import re
from dataclasses import dataclass

from .paths import norm_windows
from .registry import Host
from .remote import Remote, RemoteError, run, run_native, run_raw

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

# The same on a Windows host's Git-Bash: a root may also be a drive path `C:/...` (the one form,
# paths.norm_windows), which Git-Bash's find takes as it is and prints back in that form.
_SCAN_WINDOWS = _SCAN.replace("case $root in /*)", "case $root in /*|[A-Za-z]:/*)")


# The OS probe, sent as the plain ssh command: a posix shell and Git-Bash run it (Git-Bash says
# MINGW64_NT-...); cmd.exe and PowerShell find no such program and fail. No character any of them
# reads specially. busybox-w32 and uutils as DefaultShell say Windows_NT (k80).
PROBE_COMMAND = "uname -s"
_WINDOWS_UNAME = re.compile(r"^(MINGW|MSYS|CYGWIN|Windows_NT)", re.MULTILINE)
# In this order (k80): the 64-bit installer, the 32-bit one (same form), a per-user install.
_GIT_KEYS = (r"HKLM\SOFTWARE\GitForWindows", r"HKLM\SOFTWARE\WOW6432Node\GitForWindows",
             r"HKCU\SOFTWARE\GitForWindows")
# REG_SZ only, as the Git for Windows installer writes it: reg.exe shows a REG_EXPAND_SZ unexpanded
# (%ProgramFiles%\Git), and expanding it would need the host's environment; such a value counts
# as none. [ \t], not \s: an empty value must not reach into the next line.
_INSTALL_PATH = re.compile(r"^[ \t]*InstallPath[ \t]+REG_SZ[ \t]+(\S.*?)[ \t]*\r?$", re.MULTILINE)


class GitForWindowsMissing(Exception):
    """A Windows host without Git for Windows (Claude Code needs it there)."""


# The login shell check of a posix host (docs/architecture.md 7 point 1, k43): this argument goes
# the normal way (`bash -lc` plus shlex, through the user's login shell) and must come back as it
# is. fish reads backslash escapes inside single quotes (the pair collapses), tcsh stops at `!`
# and at the newline; a POSIX shell (bash, zsh, sh) passes it on unchanged.
SHELL_PROBE = "a\\\\b 'c' $d !e\nf"
LOGIN_SHELL_MESSAGE = ("Die Anmeldeshell verändert die Befehlszeile (z. B. fish, tcsh); "
                       "für diesen Nutzer bash, zsh oder sh einstellen.")
BASH_MISSING_MESSAGE = ("bash wurde auf %s nicht gefunden; jeder Befehl läuft dort als bash -lc, "
                        "also muss bash installiert sein.")


class LoginShellError(Exception):
    """A posix host whose login shell bends the command line, or one without bash."""


# A Windows host where Git-Bash finds claude only as npm's shims (k85): a session starts claude
# natively there (k77), and CreateProcess runs only claude.exe; claude.cmd would need cmd.exe,
# which reads & | ^ %VAR% in the prompt.
NATIVE_CLAUDE_MESSAGE = (
    "Auf %s findet Git-Bash claude, aber kein claude.exe auf dem PATH (etwa nur die npm-Installation mit "
    "claude.cmd). Eine Sitzung startet claude dort nativ, und das geht nur mit claude.exe vom nativen "
    "Installer (Schritt 4 der Windows-Anleitung); claude.cmd bräuchte cmd.exe, das & | ^ %%VAR%% im Auftrag "
    "auswertet. Der Nutzer richtet Claude Code auf %s mit dem nativen Installer ein, dann erneut add; die "
    "Installation ist nicht Teil dieses Werkzeugs.")


class NativeClaudeMissing(Exception):
    """A Windows host whose claude is not claude.exe (an npm install, `claude.cmd`)."""


def check_login_shell(remote: Remote) -> None:
    """Raise LoginShellError unless SHELL_PROBE comes back byte for byte; ssh's own failures stay
    a RemoteError."""
    done = run(remote, ["printf", "%s", SHELL_PROBE])
    if done.rc == 127:
        raise LoginShellError(BASH_MISSING_MESSAGE % remote.host)
    if done.rc != 0 or done.out != SHELL_PROBE:
        raise LoginShellError(LOGIN_SHELL_MESSAGE)


@dataclass(frozen=True)
class HostOs:
    os: str                 # "posix" or "windows"
    bash: str | None = None  # Windows: <InstallPath>\bin\bash.exe of Git for Windows


def detect_os(remote: Remote) -> HostOs:
    """posix or Windows, and on Windows the Git-Bash to run every script with (docs/architecture.md
    7.2 point 1). Git for Windows: InstallPath under the keys of _GIT_KEYS in their order, the first
    whose bin\\bash.exe exists (k80); not usr\\bin\\bash.exe and not a bare `bash`, which may be
    WSL's. scoop and a portable Git write no key and are not searched."""
    probe = run_raw(remote, PROBE_COMMAND)
    if probe.rc == 0 and not _WINDOWS_UNAME.search(probe.out):
        return HostOs("posix")
    windows = dataclasses.replace(remote, os="windows", bash=None)
    checked = []
    for key in _GIT_KEYS:
        bash = git_bash_at(windows, key)
        if bash:
            checked.append(bash)
            if bash_exists(windows, bash):
                return HostOs("windows", bash)
    if checked:
        raise GitForWindowsMissing(
            "%s: Git for Windows ist in der Registry eingetragen, aber seine Git-Bash fehlt (nicht "
            "gefunden: %s). Git for Windows mit seinem Installer neu einrichten oder reparieren."
            % (remote.host, ", ".join(checked)))
    raise GitForWindowsMissing(
        "%s ist ein Windows-Rechner ohne Git for Windows (kein InstallPath vom Typ REG_SZ unter "
        "%s); dieses Werkzeug braucht es dort, weil Hook, Projektsuche und Bote in Git-Bash laufen. "
        "Ein Git aus scoop oder ein portables Git trägt sich dort nicht ein und wird nicht gesucht. "
        "Ausweg: Git for Windows mit seinem Installer einrichten; die Installation ist nicht Teil "
        "dieses Werkzeugs." % (remote.host, ", ".join(_GIT_KEYS)))


def git_bash_at(windows: Remote, key: str) -> str | None:
    """`<InstallPath>\\bin\\bash.exe` from the registry key `key` of a Windows host, None when the
    key, the value or its text is missing."""
    done = run_native(windows, ["reg", "query", key, "/v", "InstallPath"])
    found = _INSTALL_PATH.search(done.out) if done.rc == 0 else None
    return ntpath.join(found.group(1), "bin", "bash.exe") if found else None


# The characters PowerShell ends a '...' string with: the ASCII quote and the typographic ones.
_PS_QUOTES = re.compile("['\u2018\u2019\u201a\u201b]")


def bash_exists(windows: Remote, path: str) -> bool:
    """Whether the file `path` exists on a Windows host (k80), asked through the bootstrap and not
    through the Git-Bash in question. PowerShell, the bootstrap's own: the path stands in a '...'
    string, each quote character doubled, so no character of a Windows path is read specially, and
    the command line carries no `"` (list2cmdline only quotes it); cmd's `if exist` would expand a
    `%` in the path. rc 0: it exists; ssh's failures stay a RemoteError."""
    script = "if([IO.File]::Exists('%s')){exit 0};exit 1" % _PS_QUOTES.sub(lambda m: m.group(0) * 2, path)
    done = run_native(windows, ["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    return done.rc == 0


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
    """`claude` (if present) first, then the confirmed `claude_with_*` starters, sorted. A Windows
    host where Git-Bash finds `claude` but no `claude.exe` raises NativeClaudeMissing (k85)."""
    candidates: set[str] = set()

    doctor = _bash(remote, 'command -v ack-doctor >/dev/null 2>&1 && exec ack-doctor; exit 0')
    if doctor.rc == 0:
        candidates.update(n for n in parse_ack_doctor(doctor.out) if COMMAND_RE.fullmatch(n))

    compgen = _bash(remote, "compgen -c claude_with_; exit 0")
    candidates.update(parse_compgen(compgen.out))

    ordered = ["claude", *sorted(candidates)]
    windows = remote.os == "windows"
    confirmed = set(_bash(remote, _CONFIRM, *ordered, *(["claude.exe"] if windows else [])).out.splitlines())
    if windows and "claude" in confirmed and "claude.exe" not in confirmed:
        raise NativeClaudeMissing(NATIVE_CLAUDE_MESSAGE % (remote.host, remote.host))
    return [c for c in ordered if c in confirmed]


def scan_projects(remote: Remote, roots: list[str], max_depth: int = 3) -> list[ProjectCandidate]:
    """Folders with a CLAUDE.md up to `max_depth` levels below each root (a leading `~` is
    expanded on the machine); a missing root is skipped. Paths come back absolute.

    On a Windows host a root is taken in any spelling (`C:\\src`, `/c/src`, `~/dev`, `~\\dev`), one
    that is no Windows folder is skipped, and every path comes back as `C:/...`, each folder once
    whatever its case."""
    windows = remote.os == "windows"
    if windows:
        roots = [r for r in (_placed(root) for root in roots) if r is not None]
    seen: dict[str, ProjectCandidate] = {}
    for root in roots:
        out = _bash(remote, _SCAN_WINDOWS if windows else _SCAN, root, str(int(max_depth)), str(HEAD_LINES),
                    timeout=120).out
        parts = out.split("\0")
        for i in range(0, len(parts) - 1, 2):
            path, head = parts[i], parts[i + 1]
            if windows:
                path = _placed(path)
                if path is None:
                    continue
            # NTFS ignores case: on Windows `C:/Src/x` and `c:/src/x` are one folder, the first found kept (k84)
            seen.setdefault(path.casefold() if windows else path, ProjectCandidate(path=path, claude_md_head=head))
    return list(seen.values())


def _placed(path: str) -> str | None:
    """A Windows path in the one form; None for one that is no Windows folder."""
    try:
        return norm_windows(path)
    except ValueError:
        return None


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

"""The command that leads a human into a followed or foreign session that waits (card k110,
docs/architecture.md 6.9 "Fremde Sitzung wartet"). The Sessions page shows it with a copy button; the
user pastes it into a terminal. Nothing here runs it.

`<ssh_command words> -t <alias> -- <remote command>`, as `remote._ssh` places the host and `--`, but
with `-t` (the user needs a terminal) before the alias, because Windows OpenSSH takes options after the
target as part of the command, and without `BatchMode` (the user's terminal may ask):

- POSIX host: the one word `bash -lc 'claude attach <id>'`: the plugin runs every command there in the
  login shell (`remote._command_line`), where `claude` gets its PATH.
- Windows host: `claude attach <id>`, three words that cmd.exe, PowerShell and Git-Bash read alike. Not
  the plugin's bootstrap (`remote.WINDOWS_COMMAND`): it reads its program from stdin and gives no terminal.

The words are quoted for the shell of the machine the backend runs on, where the user pastes: PowerShell
on Windows (Desktop's terminal starts `pwsh`, else Windows PowerShell 5.1), POSIX elsewhere. PowerShell
gets single quotes only, `'` and the quotes it reads as `'` doubled, and the call operator `& ` when the
program itself had to be quoted. Under PowerShell every word but the program and the option words (those
starting with `-`, `--` included) is single-quoted, always: the alias, the session id, every word after `--`,
an option's value. PowerShell reads a bare number-like word as a number (`12e45678`, `1kb`, `0x10`), and a
short id or an alias can look like one; quoting each such word is simpler than telling them apart. An option
word stays bare unless Windows PowerShell 5.1 would split it (a `.`, `:` or `=` in it, `-oPort=22`). Not run
in PowerShell here: not exercised on Windows.
"""
from __future__ import annotations

import re
import shlex
import sys
from collections.abc import Sequence

from .registry import _ALIAS, OSES
from .sessions import _check_id

# Control characters (line ends, NUL, C1): the command would no longer be one line.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
# A word that stays bare at the start of a PowerShell command, where a leading digit, `-`, `.` or `+`
# would read as an expression or an operator.
_PS_BARE_PROGRAM = re.compile(r"[A-Za-z_][A-Za-z0-9_./:\\=%+-]*")
# A word starting with `-` that Windows PowerShell 5.1 passes on as it is: it splits `-a.b` and `-a:b`.
_PS_BARE_OPTION = re.compile(r"-[A-Za-z0-9-]*")
_PS_QUOTES = re.compile("['\u2018\u2019\u201a\u201b]")


def backend_os() -> str:
    """The OS of the machine this backend runs on, i.e. of the shell the user pastes into."""
    return "windows" if sys.platform == "win32" else "posix"


def _word(word, what: str) -> str:
    if not isinstance(word, str) or not word:
        raise ValueError("%s: empty or not a string: %r" % (what, word))
    if _CONTROL.search(word):
        raise ValueError("%s: control character in %r" % (what, word))
    return word


def _ps_word(word: str, program: bool) -> str:
    if program:
        bare = _PS_BARE_PROGRAM.fullmatch(word)
    elif word.startswith("-"):
        bare = _PS_BARE_OPTION.fullmatch(word)
    else:  # quoted even when it looks safe: bare, PowerShell may read it as a number (12e45678, 1kb)
        bare = None
    return word if bare else "'" + _PS_QUOTES.sub(lambda m: m.group() * 2, word) + "'"


def _powershell(words: list[str]) -> str:
    quoted = [_ps_word(w, i == 0) for i, w in enumerate(words)]
    line = " ".join(quoted)
    return "& " + line if quoted[0] != words[0] else line


def attach_command(ssh_command: Sequence[str], alias: str, host_os: str, session_id: str, *,
                   backend_os: str) -> str:
    """The line that attaches session `session_id` (the listed short id) on registry host `alias`
    (whose os is `host_os`), quoted for `backend_os`'s shell. Anything outside the rules is a ValueError."""
    if host_os not in OSES:
        raise ValueError("host os must be one of %s, not %r" % (list(OSES), host_os))
    if backend_os not in OSES:
        raise ValueError("backend os must be one of %s, not %r" % (list(OSES), backend_os))
    if isinstance(ssh_command, (str, bytes)) or not isinstance(ssh_command, Sequence) or not ssh_command:
        raise ValueError("ssh_command must be a non-empty list of words: %r" % (ssh_command,))
    ssh = [_word(w, "ssh_command") for w in ssh_command]
    if not isinstance(alias, str) or not _ALIAS.fullmatch(alias) or alias.startswith("-"):
        raise ValueError("invalid host alias: %r" % (alias,))
    _check_id(session_id)
    attach = ["claude", "attach", session_id]
    remote = ["bash -lc " + shlex.quote(" ".join(attach))] if host_os == "posix" else attach
    words = [*ssh, "-t", alias, "--", *remote]
    return _powershell(words) if backend_os == "windows" else shlex.join(words)

"""The ssh layer: run a command on a remote host and report failures clearly.

Only the standard library. Note: ssh exits 255 for its own failures, and a remote command that
itself exits 255 cannot be told apart from that; it is reported as a RemoteError too.

The command is always built the same way:
`<ssh...> -o BatchMode=yes -o ConnectTimeout=10 <host> -- "bash -lc '<cd ... && exec argv>'"`.
"""
from __future__ import annotations

import re
import shlex
import subprocess
from dataclasses import dataclass


# The host stands before `--`, so it must never be readable as an ssh option: no leading "-".
# Optional `user@`; underscores are allowed because ssh config aliases use them.
_HOST = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9._-]*@)?[A-Za-z0-9_][A-Za-z0-9._-]*")


@dataclass(frozen=True)
class Remote:
    host: str
    ssh: tuple[str, ...] = ("ssh",)

    def __post_init__(self):
        if not isinstance(self.host, str) or not _HOST.fullmatch(self.host):
            raise ValueError("invalid ssh host: %r" % (self.host,))


@dataclass
class Completed:
    rc: int
    out: str
    err: str


class RemoteError(Exception):
    """ssh itself failed: reason is "unreachable", "timeout" or "auth"."""

    def __init__(self, host: str, reason: str, detail: str = ""):
        self.host = host
        self.reason = reason
        self.detail = detail
        message = "ssh to %s failed: %s" % (host, reason)
        if detail:
            message += " (%s)" % detail
        super().__init__(message)


def _cd(cwd: str) -> str:
    if cwd == "~":
        return 'cd "$HOME"'
    if cwd.startswith("~/"):
        return 'cd "$HOME"/' + shlex.quote(cwd[2:])
    return "cd " + shlex.quote(cwd)


def _command_line(remote: Remote, argv: list[str], cwd: str | None) -> list[str]:
    if not argv:
        raise ValueError("argv must not be empty")
    inner = "exec " + shlex.join(argv)
    if cwd is not None:
        inner = _cd(cwd) + " && " + inner
    return [
        *remote.ssh,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        remote.host,
        "--",
        "bash -lc " + shlex.quote(inner),
    ]


def _start_failed(remote: Remote, exc: OSError) -> RemoteError:
    return RemoteError(remote.host, "unreachable", "cannot start %s: %s" % (remote.ssh[0], exc))


def run(remote: Remote, argv: list[str], *, cwd: str | None = None,
        stdin: str | None = None, timeout: float = 30) -> Completed:
    cmd = _command_line(remote, argv, cwd)
    try:
        proc = subprocess.run(
            cmd, input=stdin, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            stdin=None if stdin is not None else subprocess.DEVNULL)
    except subprocess.TimeoutExpired:  # run() has already killed the child
        raise RemoteError(remote.host, "timeout", "no answer within %ss" % timeout) from None
    except FileNotFoundError as exc:
        raise _start_failed(remote, exc) from None
    if proc.returncode == 255:
        reason = "auth" if "Permission denied" in proc.stderr else "unreachable"
        raise RemoteError(remote.host, reason, proc.stderr.strip())
    return Completed(proc.returncode, proc.stdout, proc.stderr)


def spawn(remote: Remote, argv: list[str], *, cwd: str | None = None) -> subprocess.Popen:
    cmd = _command_line(remote, argv, cwd)
    try:
        return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace")
    except FileNotFoundError as exc:
        raise _start_failed(remote, exc) from None

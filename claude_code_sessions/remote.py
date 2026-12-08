"""The ssh layer: run a command on a remote host and report failures clearly.

Only the standard library. Note: ssh exits 255 for its own failures, and a remote command that
itself exits 255 cannot be told apart from that; it is reported as a RemoteError too.

The command is always built the same way:
`<ssh...> -o BatchMode=yes -o ConnectTimeout=10 <host> -- "bash -lc '<marker> && <cd ... && exec argv>'"`.

The login profile may print to stdout before the command runs. So every call first prints a
marker line (random per call, a shell word of its own, after a newline that ends a banner
without one); everything up to and including the first line that is exactly the marker is dropped.
"""
from __future__ import annotations

import re
import secrets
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


def _new_marker() -> str:
    return "hccs-" + secrets.token_hex(16)


def after_marker(lines, marker: str):
    """Yield the lines after the first line that is exactly `marker`; all of them if it never came."""
    held = []
    for line in lines:
        if held is None:
            yield line
        elif line.rstrip("\r\n") == marker:
            held = None
        else:
            held.append(line)
    if held:
        yield from held


def strip_login_output(text: str, marker: str) -> str:
    """The text after the first marker line; unchanged when the marker never came."""
    return "".join(after_marker(text.splitlines(keepends=True), marker))


class _MarkedStream:
    """A text stream that hides everything up to and including the marker line.

    If the stream ends without the marker, the held-back text is given out unchanged.
    """

    def __init__(self, stream, marker: str):
        self._stream = stream
        self._marker = marker
        self._started = False
        self._ready = []  # lines to give out first (reversed)

    def _fill(self):
        if self._started:
            return
        held = []
        for line in self._stream:
            if line.rstrip("\r\n") == self._marker:
                self._started = True
                return
            held.append(line)
        self._started = True  # end of output, no marker: everything is the command's
        self._ready = held[::-1]

    def readline(self) -> str:
        self._fill()
        if self._ready:
            return self._ready.pop()
        return self._stream.readline()

    def read(self, size: int = -1) -> str:
        self._fill()
        head = ""
        while self._ready and (size < 0 or len(head) < size):
            head += self._ready.pop()
        if size < 0:
            return head + self._stream.read()
        if len(head) > size:  # keep the surplus for the next read
            self._ready.append(head[size:])
            return head[:size]
        return head + self._stream.read(size - len(head)) if len(head) < size else head

    def readlines(self, hint: int = -1) -> list[str]:
        lines = []
        total = 0
        while hint <= 0 or total < hint:
            line = self.readline()
            if not line:
                break
            lines.append(line)
            total += len(line)
        return lines

    def __iter__(self):
        return self

    def __next__(self) -> str:
        line = self.readline()
        if not line:
            raise StopIteration
        return line

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _command_line(remote: Remote, argv: list[str], cwd: str | None, marker: str) -> list[str]:
    if not argv:
        raise ValueError("argv must not be empty")
    inner = "exec " + shlex.join(argv)
    if cwd is not None:
        inner = _cd(cwd) + " && " + inner
    inner = "printf '\\n%s\\n' " + shlex.quote(marker) + " && " + inner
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


def _no_window() -> int:
    """creationflags that keep ssh from opening a console window: only Windows has the flag."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _decode(data: bytes) -> str:
    """UTF-8 with universal newlines, as text mode would have read it."""
    return data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def run(remote: Remote, argv: list[str], *, cwd: str | None = None,
        stdin: str | None = None, timeout: float = 30) -> Completed:
    marker = _new_marker()
    cmd = _command_line(remote, argv, cwd, marker)
    # Bytes, not text mode: on Windows text mode writes "\n" as "\r\n", and the Linux host's
    # bash then fails on a script sent this way.
    data = stdin.encode("utf-8") if stdin is not None else None
    try:
        proc = subprocess.run(
            cmd, input=data, capture_output=True, timeout=timeout,
            stdin=None if data is not None else subprocess.DEVNULL, creationflags=_no_window())
    except subprocess.TimeoutExpired:  # run() has already killed the child
        raise RemoteError(remote.host, "timeout", "no answer within %ss" % timeout) from None
    except FileNotFoundError as exc:
        raise _start_failed(remote, exc) from None
    out, err = _decode(proc.stdout), _decode(proc.stderr)
    if proc.returncode == 255:
        reason = "auth" if "Permission denied" in err else "unreachable"
        raise RemoteError(remote.host, reason, err.strip())
    return Completed(proc.returncode, strip_login_output(out, marker), err)


def spawn(remote: Remote, argv: list[str], *, cwd: str | None = None) -> subprocess.Popen:
    """Start the command; `proc.stdout` starts after the marker line, login output is dropped.

    That holds for iteration, `readline`, `read` and `readlines`. `communicate()` is not
    supported: it reads the raw pipe and would return the login output and the marker.
    """
    marker = _new_marker()
    cmd = _command_line(remote, argv, cwd, marker)
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", creationflags=_no_window())
    except FileNotFoundError as exc:
        raise _start_failed(remote, exc) from None
    proc.stdout = _MarkedStream(proc.stdout, marker)
    return proc

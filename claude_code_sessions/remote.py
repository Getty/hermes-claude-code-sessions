"""The ssh layer: run a command on a remote host and report failures clearly.

Only the standard library. Note: ssh exits 255 for its own failures, and a remote command that
itself exits 255 cannot be told apart from that; it is reported as a RemoteError too.

The command is always built the same way:
`<ssh...> -o BatchMode=yes -o ConnectTimeout=10 <host> -- "bash -lc '<marker> && <cd ... && exec argv>'"`.

The login profile may print to stdout before the command runs. So every call first prints a
marker line (random per call, a shell word of its own, after a newline that ends a banner
without one); everything up to and including the first line that is exactly the marker is dropped.

A Windows host (`Remote.os == "windows"`, docs/architecture.md 7.2) gets the same script, run by
its Git-Bash, but never on a command line: sshd hands the command to its DefaultShell (cmd.exe,
PowerShell or Git-Bash, each quoting differently), and Git-Bash splits its own Windows command line
by MSYS rules, not by those of `list2cmdline`. So the command after `--` is always the constant
`WINDOWS_COMMAND`, a PowerShell bootstrap, and everything else travels on stdin:

1. the header line `<b64 exe> <b64 args> <b64 cwd or -> <marker>` (base64 of UTF-8; args is
   one Windows command line); the bootstrap reads it byte by byte and starts exe with args in cwd
   (`~` and `~/x` below the user's home), the remaining stdin, stdout/stderr and its own
   environment inherited; `run_native` starts a program such as `claude --bg` this way;
2. for Git-Bash (exe = `Remote.bash`, args = `-lc BASH_READER`): the script, closed by a NUL;
   bash reads it byte by byte too, sets HOME to the profile, then evals it;
3. the caller's stdin.

At the end the bootstrap prints `\n<marker> rc=<n>\n`: ssh's exit code is not the program's
under a DefaultShell PowerShell, so rc comes from that line. No such line means the bootstrap
did not finish: a RemoteError.

A Remote whose `local` is set (only `here.reading` sets it, for a host proven to be this machine; k138) runs
the plain reads without ssh: `run` in the home and without `stdin`. Everything else (starts, answers, `spawn`,
`run_native`, `run_raw`) goes over ssh for it too. The script, marker and decoding are the same; the environment
is that of a fresh login, never this process's (`_local_environment`), and exit 255 is the program's own.

`Together` puts several reads into one call.
"""
from __future__ import annotations

import base64
import os
import re
import secrets
import shlex
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace


# The host stands before `--`, so it must never be readable as an ssh option: no leading "-".
# Optional `user@`; underscores are allowed because ssh config aliases use them.
_HOST = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9._-]*@)?[A-Za-z0-9_][A-Za-z0-9._-]*")


# Read from stdin byte by byte by the Windows bootstrap below, then by BASH_READER. No cmdlets:
# loading their module writes a CLIXML progress record to a redirected stderr. The console's output
# code page goes to UTF-8 (65001) first: Windows programs such as reg.exe write to a pipe in that
# code page, by default the OEM one (437, 850), which a path with "ü" does not survive. Without a
# console the setter fails and the programs write as before. The program's environment is the one
# the bootstrap got, nothing added (k77): `claude --bg` hands its start to a daemon that keeps the
# environment of the first start and passes it on to every later session, hand-started ones too.
_BOOTSTRAP = r"""
$ProgressPreference='SilentlyContinue'
$ErrorActionPreference='Stop'
trap{[Console]::Error.WriteLine('hccs: '+$_.Exception.Message);exit 127}
try{[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)}catch{}
$i=[Console]::OpenStandardInput()
$m=[IO.MemoryStream]::new()
while(($b=$i.ReadByte()) -ne -1 -and $b -ne 10){$m.WriteByte($b)}
$f=[Text.Encoding]::ASCII.GetString($m.ToArray()).Trim().Split(' ')
if($f.Count -ne 4){throw 'bad header'}
function D($s){if($s -eq '-'){return $null};[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s))}
$k=$f[3]
function T($r){[Console]::Out.Write("`n$k rc=$r`n");[Console]::Out.Flush();exit $r}
$p=[Diagnostics.ProcessStartInfo]::new()
$p.FileName=D $f[0]
$p.Arguments=D $f[1]
$c=D $f[2]
if($c -eq $null -or $c -eq '~'){$c=$HOME}elseif($c.StartsWith('~/')){$c=[IO.Path]::Combine($HOME,$c.Substring(2))}
if(-not [IO.Directory]::Exists($c)){[Console]::Error.WriteLine("hccs: no folder $c");T 1}
$p.WorkingDirectory=$c
$p.UseShellExecute=$false
try{$x=[Diagnostics.Process]::Start($p)}catch{[Console]::Error.WriteLine('hccs: cannot start '+$p.FileName+': '+$_.Exception.Message);T 127}
$x.WaitForExit()
T $x.ExitCode
"""

# The command after `--` on a Windows host, the same for every call. Only [A-Za-z0-9 +/=-]: it reads
# the same under cmd.exe, PowerShell and Git-Bash, and stays below Git-Bash's ~8190 `-c` limit.
WINDOWS_COMMAND = ("powershell -NoProfile -NonInteractive -EncodedCommand "
                   + base64.b64encode(_BOOTSTRAP.strip().encode("utf-16-le")).decode("ascii"))

# Git-Bash's script on a Windows host: read the real script from stdin up to a NUL, set HOME to the
# profile, run it. Only this constant is on bash's command line (no backslash: MSYS and
# list2cmdline agree on it). HOME = the profile (k77): the hook folder, ~/.claude.json and every `~`
# of the plugin's scripts are then the profile Claude Code uses, also where the user set HOME to
# another folder; the programs the script runs inherit it.
BASH_READER = "IFS= read -r -d '' s && HOME=$(cygpath -u \"$USERPROFILE\") && export HOME && eval \"$s\""

OSES = ("posix", "windows")


@dataclass(frozen=True)
class Remote:
    host: str
    ssh: tuple[str, ...] = ("ssh",)
    os: str = "posix"            # "windows": every call through WINDOWS_COMMAND
    bash: str | None = None      # Windows: the Git-Bash that runs the scripts
    # time.monotonic() after which no call waits any longer, whatever its own timeout (k44); `spawn` is
    # not bound by it
    deadline: float | None = field(default=None, compare=False)
    # this host is this machine: plain reads run without ssh (k138); called with the reason when such a read
    # hangs or cannot start
    local: Callable[[str], None] | None = field(default=None, compare=False)
    together: Together | None = field(default=None, compare=False)

    def __post_init__(self):
        if not isinstance(self.host, str) or not _HOST.fullmatch(self.host):
            raise ValueError("invalid ssh host: %r" % (self.host,))
        if self.os not in OSES:
            raise ValueError("invalid os: %r" % (self.os,))


@dataclass
class Completed:
    rc: int
    out: str
    err: str


class RemoteError(Exception):
    """ssh itself, or the call without it (`local`), failed: reason is "unreachable", "timeout" or "auth"."""

    def __init__(self, host: str, reason: str, detail: str = "", *, local: bool = False):
        self.host = host
        self.reason = reason
        self.detail = detail
        message = "%s %s failed: %s" % ("the local call on" if local else "ssh to", host, reason)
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
    `marker_seen`: the marker came, so the remote side did start (k155).
    """

    def __init__(self, stream, marker: str):
        self._stream = stream
        self._marker = marker
        self._started = False
        self.marker_seen = False
        self._ready = []  # lines to give out first (reversed)

    def _fill(self):
        if self._started:
            return
        held = []
        for line in self._stream:
            if line.rstrip("\r\n") == self._marker:
                self._started = self.marker_seen = True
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


def _ssh(remote: Remote, command: str) -> list[str]:
    return [*remote.ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", remote.host, "--", command]


class _TrailerStream:
    """A text stream without the Windows bootstrap's end line `\\n<marker> rc=<n>\\n`.

    Lines go out as they come. Only an empty line is held back, until the next line shows whether
    it was the end line's leading newline. A last line without "\\n" from the program comes out
    with the "\\n" of the end line.
    """

    def __init__(self, stream, marker: str):
        self._stream = stream
        self._trailer = _trailer(marker)
        self._next = []    # a line read ahead
        self._ended = False
        self._rest = ""    # surplus of a read(size)

    def _raw(self) -> str:
        return self._next.pop() if self._next else self._stream.readline()

    def _is_trailer(self, line: str) -> bool:
        return self._trailer.fullmatch(line.rstrip("\r\n")) is not None

    def readline(self) -> str:
        if self._rest:
            line, nl, rest = self._rest.partition("\n")
            self._rest = rest
            return line + nl if nl else line + self.readline()
        if self._ended:
            return ""
        line = self._raw()
        if line == "\n":
            ahead = self._raw()
            if self._is_trailer(ahead):
                self._ended = True
                return ""
            if ahead:
                self._next.append(ahead)
        elif self._is_trailer(line):
            self._ended = True
            return ""
        return line

    def read(self, size: int = -1) -> str:
        text = ""
        while size < 0 or len(text) < size:
            line = self.readline()
            if not line:
                break
            text += line
        if 0 <= size < len(text):
            self._rest = text[size:] + self._rest
            text = text[:size]
        return text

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


def _posix_script(argv: list[str], cwd: str | None, marker: str) -> str:
    """What `bash -lc` runs on a posix host."""
    if not argv:
        raise ValueError("argv must not be empty")
    inner = "exec " + shlex.join(argv)
    if cwd is not None:
        inner = _cd(cwd) + " && " + inner
    return "printf '\\n%s\\n' " + shlex.quote(marker) + " && " + inner


def _command_line(remote: Remote, argv: list[str], cwd: str | None, marker: str) -> list[str]:
    return _ssh(remote, "bash -lc " + shlex.quote(_posix_script(argv, cwd, marker)))


def _b64(text: str | None) -> str:
    return "-" if text is None else base64.b64encode(text.encode("utf-8", "replace")).decode("ascii")


def _header(exe: str, args: list[str], cwd: str | None, marker: str) -> bytes:
    """The first stdin line of a Windows call (see the module text)."""
    return ("%s %s %s %s\n" % (_b64(exe), _b64(subprocess.list2cmdline(args)), _b64(cwd), marker)).encode("ascii")


def _windows_script(remote: Remote, argv: list[str], marker: str) -> bytes:
    """What BASH_READER reads: the posix script and its NUL."""
    if not argv:
        raise ValueError("argv must not be empty")
    if not remote.bash:
        raise ValueError("a Windows host needs the path of its Git-Bash: %s" % remote.host)
    if any("\0" in a for a in argv):
        raise ValueError("embedded null byte")  # as subprocess says it on a posix host
    return _posix_script(argv, None, marker).encode("utf-8", "replace") + b"\0"


def _windows_stdin(remote: Remote, argv: list[str], cwd: str | None, marker: str) -> bytes:
    """Header and script of a Windows call: Git-Bash runs the posix script (marker, exec argv);
    the cwd is the bootstrap's."""
    if cwd is not None and "\0" in cwd:
        raise ValueError("embedded null byte")
    script = _windows_script(remote, argv, marker)
    return _header(remote.bash, ["-lc", BASH_READER], cwd, marker) + script


def _trailer(marker: str) -> re.Pattern:
    return re.compile(re.escape(marker) + r" rc=(-?[0-9]+)")


def _windows_done(remote: Remote, proc, marker: str, *, login_output: bool) -> Completed:
    """rc from the trailer line; without one the call did not finish (a RemoteError)."""
    out, err = _decode(proc.stdout), _decode(proc.stderr)
    end = out.rfind("\n" + marker + " rc=")
    found = _trailer(marker).match(out, end + 1) if end >= 0 else None
    if found is None:
        reason = "auth" if proc.returncode == 255 and "Permission denied" in err else "unreachable"
        detail = err.strip()
        raise RemoteError(remote.host, reason, (detail + "; " if detail else "")
                          + "no end line from the Windows bootstrap (ssh exit %d)" % proc.returncode)
    out = out[:end]
    return Completed(int(found.group(1)), strip_login_output(out, marker) if login_output else out, err)


def _start_failed(remote: Remote, exc: OSError) -> RemoteError:
    return RemoteError(remote.host, "unreachable", "cannot start %s: %s" % (remote.ssh[0], exc))


def _no_window() -> int:
    """creationflags that keep ssh from opening a console window: only Windows has the flag."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _decode(data: bytes) -> str:
    """What text mode gave: UTF-8 with replacement, "\\r\\n" and a lone "\\r" read as "\\n"."""
    return data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def _time_left(remote: Remote, timeout: float) -> float:
    if remote.deadline is not None:
        timeout = min(timeout, remote.deadline - time.monotonic())
        if timeout <= 0:
            raise RemoteError(remote.host, "timeout", "not asked: the overall time is used up",
                              local=remote.local is not None)
    return timeout


def _call(remote: Remote, cmd: list[str], data: bytes | None, timeout: float):
    timeout = _time_left(remote, timeout)
    # Binary mode: in text mode Popen on Windows writes every "\n" of the input as "\r\n".
    # stderr is a file: Windows' own ssh.exe never ends after a failure of its own when it is a pipe (k161).
    try:
        with tempfile.TemporaryFile() as err:
            done = subprocess.run(
                cmd, input=data, stdout=subprocess.PIPE, stderr=err, timeout=timeout,
                stdin=None if data is not None else subprocess.DEVNULL, creationflags=_no_window())
            err.seek(0)
            done.stderr = err.read()
            return done
    except subprocess.TimeoutExpired:  # run() has already killed the child
        raise RemoteError(remote.host, "timeout", "no answer within %gs" % round(timeout, 1)) from None
    except OSError as exc:  # missing, not executable, no program for Windows (WinError 193), ... (k126)
        raise _start_failed(remote, exc) from None


# --- without ssh (k138) ------------------------------------------------------------------------

# What a program needs of a Windows user's environment; read by name, so that nothing else of this process
# (CLAUDE*, HERMES_*, a provider's key) reaches it.
_WINDOWS_NAMES = (
    "ALLUSERSPROFILE", "APPDATA", "CommonProgramFiles", "CommonProgramFiles(x86)", "CommonProgramW6432",
    "COMPUTERNAME", "ComSpec", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "OS", "PATH",
    "PATHEXT", "PROCESSOR_ARCHITECTURE", "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
    "PUBLIC", "SystemDrive", "SystemRoot", "TEMP", "TMP", "USERDOMAIN", "USERNAME", "USERPROFILE", "windir")
_KILL_WAIT_S = 5


def _account() -> tuple[str, str, str]:
    """Home, name and login shell of the user this process runs as, from the system's user list."""
    import pwd  # posix only
    me = pwd.getpwuid(os.getuid())
    return me.pw_dir, me.pw_name, me.pw_shell


def local_home(os_name: str) -> str:
    """The home a login of this user on this machine gets."""
    return os.environ.get("USERPROFILE") or "" if os_name == "windows" else _account()[0]


def _local_environment(os_name: str) -> dict[str, str]:
    """The environment of a call without ssh: what a login starts from; the login profile adds the rest."""
    if os_name == "windows":
        found = ((name, os.environ.get(name)) for name in _WINDOWS_NAMES)
        return {name: value for name, value in found if value is not None}
    home, name, shell = _account()
    return {"HOME": home, "USER": name, "LOGNAME": name, "SHELL": shell, "PATH": "/usr/local/bin:/usr/bin:/bin"}


def _kill_tree(proc: subprocess.Popen) -> None:
    """End `proc` and what it started; never raises, waits a bounded time."""
    try:
        if hasattr(os, "killpg") and os.getpgid(proc.pid) == proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)
        else:  # a program whose starter already ended is not in taskkill's tree; it holds up nothing here
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=_KILL_WAIT_S,
                           creationflags=_no_window())
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
        proc.wait(_KILL_WAIT_S)
    except (OSError, subprocess.SubprocessError):
        pass


def _run_local(remote: Remote, argv: list[str], cwd: str | None, timeout: float) -> Completed:
    """`run` without ssh, in the home. Input and output are files, not pipes: a child that outlives the call and holds them
    (a daemon, on Windows a program the kill missed) cannot block it."""
    marker = _new_marker()
    if remote.os == "windows":
        cmd, data = [remote.bash, "-lc", BASH_READER], _windows_script(remote, argv, marker)
    else:
        cmd, data = ["bash", "-lc", _posix_script(argv, cwd, marker)], b""
    timeout = _time_left(remote, timeout)
    try:
        with tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            given.write(data)
            given.seek(0)
            # Its own session: the kill takes the tree. On Windows the hidden console of CREATE_NO_WINDOW is
            # inherited by every program below; DETACHED_PROCESS would give each its own window.
            proc = subprocess.Popen(cmd, stdin=given, stdout=out, stderr=err, env=_local_environment(remote.os),
                                    cwd=local_home(remote.os), start_new_session=True, creationflags=_no_window())
            try:
                proc.wait(timeout)
            except BaseException:
                _kill_tree(proc)
                raise
            out.seek(0)
            err.seek(0)
            return Completed(proc.returncode, strip_login_output(_decode(out.read()), marker), _decode(err.read()))
    except subprocess.TimeoutExpired:
        detail = "no answer within %gs" % round(timeout, 1)
        remote.local(detail)
        raise RemoteError(remote.host, "timeout", detail, local=True) from None
    except (OSError, KeyError) as exc:  # no bash, no home, no temp folder; KeyError: no such user
        detail = "cannot start %s: %s" % (cmd[0], exc)
        remote.local(detail)
        raise RemoteError(remote.host, "unreachable", detail, local=True) from None


# --- several reads in one call (k138) ----------------------------------------------------------

# $1 = mark, then per command the number of its words and the words. After each command's output a NUL, the mark,
# its exit code and a NUL; after its error output the same without the code.
_TOGETHER = r"""
m=$1; shift
while [ $# -gt 0 ]; do
  n=$1; shift
  "${@:1:n}" </dev/null; r=$?
  shift "$n"
  printf '\0%s %s\0' "$m" "$r"; printf '\0%s\0' "$m" >&2
done
"""


class Together:
    """Commands that one call runs one after the other, as soon as the first of them is asked for with `run`
    on a Remote that carries this. Each has its own exit code and output, and its answer is handed out once, up
    to `fresh_s` after the call; after that, and for any other command, `run` asks as ever. When the call fails,
    every command has failed with it; only after a timeout the others are asked alone, since one that hangs
    must not cost the rest."""

    def __init__(self, *commands: list[str], fresh_s: float = 5):
        self._waiting = [list(c) for c in commands]
        self._fresh_s = fresh_s
        self._answers: list[tuple[list[str], Completed | RemoteError]] | None = None
        self._at = 0.0

    def _take(self, remote: Remote, argv: list[str], timeout: float) -> Completed | None:
        """The answer to `argv`, None when it is to be asked alone."""
        if self._answers is None:
            if argv not in self._waiting:
                return None
            self._answers = self._ask(remote, argv, timeout)
            self._at = time.monotonic()
        found = next((a for a in self._answers if a[0] == argv), None)
        if found is None:
            return None
        self._answers.remove(found)
        if time.monotonic() - self._at >= self._fresh_s:
            return None
        if isinstance(found[1], RemoteError):
            raise found[1]
        return found[1]

    def answered(self, argv: list[str]) -> Completed | None:
        """The answer to `argv` if the call was made and it is fresh, else None: asks nothing (k137)."""
        if self._answers is None:
            return None
        found = next((a[1] for a in self._answers if a[0] == argv), None)
        fresh = time.monotonic() - self._at < self._fresh_s
        return found if fresh and isinstance(found, Completed) else None

    def _ask(self, remote: Remote, argv: list[str], timeout: float) -> list:
        mark = _new_marker()
        words = [w for c in self._waiting for w in (str(len(c)), *c)]
        try:
            done = run(remote, ["bash", "-c", _TOGETHER, "_", mark, *words], timeout=timeout)
        except RemoteError as exc:
            return [(c, exc) for c in self._waiting if exc.reason != "timeout" or c == argv]
        ends = re.compile("\0" + mark + r" (\d+)\0")
        parts, errors = ends.split(done.out), done.err.split("\0" + mark + "\0")
        answers = []
        for n, command in enumerate(self._waiting):
            err = errors[n] if n < len(errors) else ""
            if 2 * n + 1 < len(parts):
                answers.append((command, Completed(int(parts[2 * n + 1]), parts[2 * n], err)))
            else:  # the shell ended before it
                answers.append((command, Completed(done.rc or 1, "", err or "no answer")))
        return answers


def run_raw(remote: Remote, command: str, *, timeout: float = 30) -> Completed:
    """`command` as the host's DefaultShell takes it, nothing added and nothing dropped (the OS
    probe of discovery.detect_os). ssh's exit 255 is a RemoteError, as in `run`."""
    proc = _call(remote, _ssh(remote, command), None, timeout)
    out, err = _decode(proc.stdout), _decode(proc.stderr)
    if proc.returncode == 255:
        reason = "auth" if "Permission denied" in err else "unreachable"
        raise RemoteError(remote.host, reason, err.strip())
    return Completed(proc.returncode, out, err)


def run_native(remote: Remote, argv: list[str], *, cwd: str | None = None, timeout: float = 30) -> Completed:
    """A Windows program started by the bootstrap itself, without Git-Bash (`reg query` before
    the Git-Bash path is known, `claude --bg`), in `cwd` (a folder, `~` or `~/x`; None: the
    profile), its arguments as one Windows command line, its environment untouched. `out` keeps any
    login output: there is no start marker."""
    if not argv:
        raise ValueError("argv must not be empty")
    if any("\0" in a for a in argv) or (cwd is not None and "\0" in cwd):
        raise ValueError("embedded null byte")  # as subprocess says it on a posix host
    marker = _new_marker()
    proc = _call(remote, _ssh(remote, WINDOWS_COMMAND), _header(argv[0], argv[1:], cwd, marker), timeout)
    return _windows_done(remote, proc, marker, login_output=False)


def run(remote: Remote, argv: list[str], *, cwd: str | None = None,
        stdin: str | None = None, timeout: float = 30) -> Completed:
    if cwd in (None, "~") and stdin is None:  # a plain read
        if remote.together is not None and cwd is None:
            shared, remote = remote.together, replace(remote, together=None)
            done = shared._take(remote, argv, timeout)
            if done is not None:
                return done
        if remote.local is not None:
            return _run_local(remote, argv, cwd, timeout)
    marker = _new_marker()
    data = None if stdin is None else stdin.encode("utf-8", "replace")
    if remote.os == "windows":
        head = _windows_stdin(remote, argv, cwd, marker)
        proc = _call(remote, _ssh(remote, WINDOWS_COMMAND), head + (data or b""), timeout)
        return _windows_done(remote, proc, marker, login_output=True)
    proc = _call(remote, _command_line(remote, argv, cwd, marker), data, timeout)
    out, err = _decode(proc.stdout), _decode(proc.stderr)
    if proc.returncode == 255:
        reason = "auth" if "Permission denied" in err else "unreachable"
        raise RemoteError(remote.host, reason, err.strip())
    return Completed(proc.returncode, strip_login_output(out, marker), err)


def spawn(remote: Remote, argv: list[str], *, cwd: str | None = None) -> subprocess.Popen:
    """Start the command; `proc.stdout` starts after the marker line, login output is dropped.

    That holds for iteration, `readline`, `read` and `readlines`. `communicate()` is not
    supported: it reads the raw pipe and would return the login output and the marker.

    `proc.stderr` is a binary temporary file, not a pipe (k161, see `_call`). It shares its position
    with the process: seek and read it only once the process has ended, then close it.
    """
    marker = _new_marker()
    if remote.os == "windows":
        head = _windows_stdin(remote, argv, cwd, marker)
        cmd = _ssh(remote, WINDOWS_COMMAND)
    else:
        cmd = _command_line(remote, argv, cwd, marker)
    try:
        err = tempfile.TemporaryFile()
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=err, text=True,
                                    encoding="utf-8", errors="replace", creationflags=_no_window())
        except BaseException:
            err.close()
            raise
    except OSError as exc:  # missing, not executable, no program for Windows (WinError 193), ... (k126)
        raise _start_failed(remote, exc) from None
    proc.stderr = err
    proc.stdout = _MarkedStream(proc.stdout, marker)
    if remote.os == "windows":
        proc.stdout = _TrailerStream(proc.stdout, marker)
        try:  # bytes: the text layer of a Windows Popen would write "\r\n"
            proc.stdin.buffer.write(head)
            proc.stdin.flush()
        except OSError:  # ssh already ended: no trailer comes, stderr says why
            pass
    return proc

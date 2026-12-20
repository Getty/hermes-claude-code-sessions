"""k110: the command that leads into a foreign or followed session (docs/architecture.md 6.9 "Fremde Sitzung
wartet", docs/hermes-interfaces.md 8f.6). The page shows it as text with a copy button; this module builds it.

Decisions of the test writer (not of the maintainer); the worker takes these. Evidence for them is in
claude_code_sessions/remote.py and tests/unit/test_login_shell.py (what the plugin's own calls do):

1. `claude_code_sessions/attach.py` offers
   `attach_command(ssh_command, alias, host_os, session_id, *, backend_os) -> str`
   and `backend_os() -> "windows" | "posix"` (`"windows"` exactly when `sys.platform == "win32"`, read at call time).
   `ssh_command` is the sequence of words of the plugin setting (`HermesHost.ssh_command()`), `alias` a registry
   alias, `host_os` the registry host's `os` ("posix" or "windows"), `session_id` the listed short id,
   `backend_os` the OS of the machine the BACKEND runs on, i.e. of the shell the user pastes into.
2. The words of the command, in this order, with `--` as the plugin's own `remote._ssh` puts it:
   `<ssh_command words> -t <alias> -- <remote command>`. `-t` stands before the alias (Windows OpenSSH takes
   options after the target as part of the command, architecture 6.9); nothing else is added (no
   BatchMode: the user's terminal may ask).
   * POSIX host: the remote command is ONE word, `bash -lc 'claude attach <id>'` (the word, shell-split, is
     ["bash", "-lc", "claude attach <id>"]). Reason: the plugin runs every command on a POSIX host as `bash -lc`
     (remote._command_line, architecture 7 "Anmeldeshell", k43) because ssh's plain remote command does not
     read the login profile, which is where claude's PATH comes from; the test below puts claude on the PATH
     only through `~/.bash_profile` and shows that the shown command reaches it.
   * Windows host: no bash, no bootstrap (the bootstrap reads its program from stdin and gives no terminal): the
     remote command is the three words `claude attach <id>`; cmd.exe, PowerShell and Git-Bash (sshd's
     DefaultShell, any of them) read these words alike, and `claude.exe` is on the PATH of an ssh session there
     (the plugin starts `claude` by name too, remote.run_native).
   * There is no local host kind: even `localhost` is an ssh host of the registry (README "Windows host").
3. The backend's shell quotes the words of `ssh_command`, the alias and the remote command, so that the shell
   splits the line into exactly these words and interprets nothing in them:
   * "posix" backend: POSIX shell rules (shlex.quote rules); a safe word may stay bare.
   * "windows" backend: PowerShell rules. Every word except the program and its option words (the words
     of `ssh_command` that start with `-`, kept bare as the PowerShell 5.1 guard requires) is in single quotes,
     always, safe or not: the alias, the session id, every word after `--`; `'` (and the curly quotes
     PowerShell reads as `'`: U+2018, U+2019, U+201A, U+201B) is doubled; `$`, backtick, `;`, `(`, `&` stay
     literal in single quotes. A program that needed quoting makes the call operator necessary: the line
     then starts with `& `; a bare first word has no `& `. Nothing else is prefixed. (No double quotes: a native
     program gets them mangled by Windows PowerShell 5.1.)
   Not run in PowerShell here (no pwsh on the development machine; not exercised on Windows): the test reads the
   line with a small PowerShell tokenizer of its own (`ps_words`) that accepts only bare safe words and single
   quoted strings, and fails on any other construct.
4. Validation: the alias must match the registry's alias rule (`[A-Za-z0-9._-]+`) and must not start with `-`
   (it stands behind `-t`: `-oProxyCommand=...` would be an option); the session id must be eight lowercase hex
   digits (the short id of `claude agents --json`, sessions._ID). Anything else raises `ValueError`, nothing is
   built. `host_os` outside ("posix", "windows"), `backend_os` outside the same, an empty `ssh_command`, an empty
   word, a word with a control character (newline, NUL: the line would not be one line) raise `ValueError` too.
"""
import json
import os
import re
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from claude_code_sessions import attach

REPO = Path(__file__).resolve().parents[2]
FAKE_SSH = str(REPO / "tests" / "fake_ssh")
FAKE_SSH_WINDOWS = str(REPO / "tests" / "fake_ssh_windows")
ID = "3f9a1c20"

SSH_FORMS = [
    ("ssh",),
    ("C:/Program Files/OpenSSH/ssh.exe",),
    ("C:\\Windows\\System32\\OpenSSH\\ssh.exe", "-F", "C:\\Users\\Jo Doe\\ssh config"),
    ("ssh", "-F", "/home/jo doe/.ssh/my config", "-o", "ProxyJump=bastion"),
    ("ssh", "-o", "ProxyCommand=echo $HOME; `id` & (x) \"y\"", "-i", "it's/key"),
    ("ssh", "-F", "C:/Users/O\u2019Neil/ssh_config", "-o", "Note=a\u2018b\u201ac\u201bd"),
]


# --- a small PowerShell reader --------------------------------------------------------------

_QUOTES = "'\u2018\u2019\u201a\u201b"
_BARE = re.compile(r"[A-Za-z0-9_./:\\=@%+,-]+")


_SPLIT_BY_PS51 = ".:="


def ps_tokens(line):
    """(word, quoted) pairs PowerShell hands a native command for `line`: bare safe words and single-quoted
    strings (a doubled quote is one literal quote); a leading `&` is returned as the word `&`. `quoted` is True
    when any part of the word was in quotes. Any other construct ($, backtick, ;, double quotes, parentheses,
    an unquoted special) is an AssertionError, and so is a bare word that starts with `-` and contains `.`, `:`
    or `=` (k116): Windows PowerShell 5.1 splits such a word in two when it hands it to a native program."""
    words, i, n = [], 0, len(line)
    while i < n:
        if line[i] == " ":
            i += 1
            continue
        word, started, in_quotes = "", False, False
        while i < n and line[i] != " ":
            ch = line[i]
            if ch in _QUOTES:
                i += 1
                started = in_quotes = True
                while True:
                    assert i < n, "unterminated quote in %r" % line
                    if line[i] in _QUOTES:
                        if i + 1 < n and line[i + 1] in _QUOTES:
                            assert line[i] == line[i + 1], "mismatched quote pair in %r" % line
                            word += line[i]
                            i += 2
                            continue
                        i += 1
                        break
                    word += line[i]
                    i += 1
            elif ch == "&" and not started and not word and not words and i + 1 < n and line[i + 1] == " ":
                word, started = "&", True
                i += 1
            else:
                m = _BARE.match(line, i)
                assert m, "unquoted special character %r at %d in %r" % (ch, i, line)
                word += m.group()
                started = True
                i = m.end()
        assert in_quotes or word == "&" or not (word.startswith("-") and any(c in word for c in _SPLIT_BY_PS51)), \
            "Windows PowerShell 5.1 splits the bare word %r in %r" % (word, line)
        words.append((word, in_quotes))
    return words


def ps_words(line):
    """The words only, see `ps_tokens`."""
    return [word for word, _ in ps_tokens(line)]


def test_the_powershell_reader_itself():
    assert ps_words("ssh -t 'a b' -- 'it''s'") == ["ssh", "-t", "a b", "--", "it's"]
    assert ps_words("& 'C:/Program Files/x.exe' -t box1") == ["&", "C:/Program Files/x.exe", "-t", "box1"]
    for bad in ("ssh $x", "ssh a;b", 'ssh "a b"', "ssh `a", "ssh 'a b", "ssh (x)"):
        with pytest.raises(AssertionError):
            ps_words(bad)
    assert ps_tokens("ssh 'a' -t") == [("ssh", False), ("a", True), ("-t", False)]


@pytest.mark.parametrize("bare", ["-oX=1", "-oUserKnownHostsFile=C:/x", "-a.b", "-a:b", "-F.x"])
def test_the_reader_rejects_what_powershell_51_splits(bare):
    """k116: a bare argument word starting with `-` and holding `.`, `:` or `=` is split by Windows PowerShell
    5.1; the reader must not accept it, so a loosened guard in attach.py turns a test red."""
    with pytest.raises(AssertionError):
        ps_words("ssh " + bare)
    assert ps_words("ssh '%s'" % bare) == ["ssh", bare]
    assert ps_words("ssh a=b x.y -t C:/x") == ["ssh", "a=b", "x.y", "-t", "C:/x"]


# --- what the words are ---------------------------------------------------------------------


def split(line, backend):
    if backend == "windows":
        words = ps_words(line)
        return words[1:] if words[:1] == ["&"] else words
    return shlex.split(line)


@pytest.mark.parametrize("backend", ["posix", "windows"])
@pytest.mark.parametrize("ssh", SSH_FORMS)
def test_a_posix_host_gets_ssh_t_alias_dashdash_and_one_login_shell_word(ssh, backend):
    line = attach.attach_command(ssh, "box1", "posix", ID, backend_os=backend)

    words = split(line, backend)

    n = len(ssh)
    assert words[:n] == list(ssh)
    assert words[n:n + 3] == ["-t", "box1", "--"], words
    assert len(words) == n + 4, "one remote word after --: %r" % (words,)
    assert shlex.split(words[-1]) == ["bash", "-lc", "claude attach " + ID]
    assert "\n" not in line


@pytest.mark.parametrize("backend", ["posix", "windows"])
@pytest.mark.parametrize("ssh", SSH_FORMS)
def test_a_windows_host_gets_the_three_words_claude_attach_id(ssh, backend):
    line = attach.attach_command(ssh, "winbox", "windows", ID, backend_os=backend)

    words = split(line, backend)

    assert words == [*ssh, "-t", "winbox", "--", "claude", "attach", ID]
    assert "\n" not in line


# k116: option words that Windows PowerShell 5.1 would split come out quoted (the reader rejects them bare).
OPTION_WORDS_51 = ["-oUserKnownHostsFile=C:/x", "-oPort=22", "-a.b", "-a:b", "-F.x", "-i=k"]


@pytest.mark.parametrize("option", OPTION_WORDS_51)
@pytest.mark.parametrize("host_os", ["posix", "windows"])
def test_an_option_word_that_powershell_51_splits_is_quoted_on_a_windows_backend(option, host_os):
    line = attach.attach_command(("ssh", option), "box1", host_os, ID, backend_os="windows")

    tokens = ps_tokens(line)

    assert tokens[:2] == [("ssh", False), (option, True)], line
    assert "'%s'" % option in line


# k118: under a Windows backend every word but the program and the option words is single-quoted.
@pytest.mark.parametrize("alias", ["12e45678", "1kb", "0x10", "1e5", "box1", "win-host.lan"])
@pytest.mark.parametrize("host_os", ["posix", "windows"])
def test_the_alias_is_single_quoted_on_a_windows_backend(alias, host_os):
    line = attach.attach_command(("ssh", "-F", "C:/my config"), alias, host_os, ID, backend_os="windows")

    tokens = ps_tokens(line)

    at = tokens.index(("-t", False))
    assert tokens[at + 1] == (alias, True), line
    assert "'%s'" % alias in line


@pytest.mark.parametrize("session_id", ["12345678", "12e45678", "1e234567", "00000000", "3f9a1c20", "0b123456"])
def test_the_windows_host_command_words_are_all_single_quoted_on_a_windows_backend(session_id):
    line = attach.attach_command(("ssh",), "box1", "windows", session_id, backend_os="windows")

    assert line == "ssh -t 'box1' -- 'claude' 'attach' '%s'" % session_id
    assert ps_tokens(line)[-3:] == [("claude", True), ("attach", True), (session_id, True)]


def test_the_posix_host_remote_word_is_single_quoted_on_a_windows_backend():
    line = attach.attach_command(("ssh",), "box1", "posix", ID, backend_os="windows")

    assert line == "ssh -t 'box1' -- 'bash -lc " + "''claude attach %s''" % ID + "'"
    assert ps_tokens(line)[-1] == ("bash -lc 'claude attach %s'" % ID, True)


@pytest.mark.parametrize("host_os", ["posix", "windows"])
def test_only_the_program_and_the_option_words_stay_bare_on_a_windows_backend(host_os):
    line = attach.attach_command(("ssh", "-F", "C:/ssh_config", "-v"), "box1", host_os, ID, backend_os="windows")

    tokens = ps_tokens(line)

    at = tokens.index(("-t", False))
    assert tokens[at + 1][1] is True, tokens
    assert tokens[at + 2] == ("--", False), tokens
    assert all(quoted for _, quoted in tokens[at + 3:]), tokens
    assert tokens[:2] == [("ssh", False), ("-F", False)]


def test_the_default_on_a_posix_backend_reads_plainly():
    line = attach.attach_command(("ssh",), "box1", "windows", ID, backend_os="posix")

    assert line == "ssh -t box1 -- claude attach 3f9a1c20"


def test_the_default_on_a_windows_backend_has_no_call_operator_and_quotes_all_but_program_and_options():
    line = attach.attach_command(("ssh",), "box1", "windows", ID, backend_os="windows")

    assert line == "ssh -t 'box1' -- 'claude' 'attach' '3f9a1c20'"


def test_a_quoted_program_path_gets_the_call_operator_on_a_windows_backend_only():
    path = "C:/Program Files/OpenSSH/ssh.exe"

    on_windows = attach.attach_command((path,), "box1", "windows", ID, backend_os="windows")
    on_posix = attach.attach_command((path,), "box1", "windows", ID, backend_os="posix")

    assert on_windows.startswith("& '%s' -t 'box1'" % path), on_windows
    assert not on_posix.startswith("&") and on_posix.startswith("'%s' -t" % path), on_posix


def test_a_bare_program_has_no_call_operator_even_when_a_later_word_is_quoted():
    line = attach.attach_command(("ssh", "-F", "C:/my config"), "box1", "posix", ID, backend_os="windows")

    assert not line.startswith("&"), line
    assert ps_words(line)[:3] == ["ssh", "-F", "C:/my config"]


def test_a_single_quote_is_doubled_in_powershell_and_the_curly_ones_too():
    line = attach.attach_command(("ssh", "-F", "it's \u2019x\u2019"), "box1", "windows", ID, backend_os="windows")

    assert ps_words(line)[:3] == ["ssh", "-F", "it's \u2019x\u2019"]
    assert "it''s" in line and "\u2019\u2019x\u2019\u2019" in line


@pytest.mark.parametrize("backend", ["posix", "windows"])
def test_the_backend_os_names_the_shell_not_the_host(backend):
    """The same ssh_command and alias, either host kind, either shell: ssh words come out identical."""
    ssh = ("ssh", "-F", "/a b/c")

    for host_os in ("posix", "windows"):
        words = split(attach.attach_command(ssh, "box1", host_os, ID, backend_os=backend), backend)
        assert words[:5] == ["ssh", "-F", "/a b/c", "-t", "box1"]


def test_backend_os_follows_the_platform(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert attach.backend_os() == "windows"
    for name in ("linux", "darwin", "freebsd14"):
        monkeypatch.setattr(sys, "platform", name)
        assert attach.backend_os() == "posix"


# --- the real shell reads it the way the words say (POSIX) -----------------------------------


@pytest.fixture
def argv_dumper(tmp_path):
    """A program that prints its argv as JSON; a path with a space and a quote in it."""
    folder = tmp_path / "bin dir's"
    folder.mkdir()
    prog = folder / "dump ssh"
    prog.write_text('#!/bin/sh\npython3 -c \'import json,sys;print(json.dumps(sys.argv[1:]))\' "$@"\n', encoding="utf-8")
    prog.chmod(prog.stat().st_mode | stat.S_IXUSR)
    return str(prog)


@pytest.mark.skipif(sys.platform == "win32", reason="runs /bin/sh")
@pytest.mark.parametrize("host_os", ["posix", "windows"])
def test_sh_hands_the_program_the_exact_words_and_interprets_nothing(argv_dumper, tmp_path, host_os):
    hostile = ("-o", "X=$(touch %s/pwned1); `touch %s/pwned2`; touch %s/pwned3 && echo 'q' \"d\" \\ *" % ((tmp_path,) * 3))
    line = attach.attach_command((argv_dumper, *hostile), "box1", host_os, ID, backend_os="posix")

    done = subprocess.run(["sh", "-c", line], capture_output=True, text=True, cwd=tmp_path, timeout=30)

    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout)
    assert got[:2] == list(hostile) and got[2:5] == ["-t", "box1", "--"], got
    assert not list(tmp_path.glob("pwned*")), "the shell interpreted a word"


# --- it reaches claude the way the plugin's own calls do (fake ssh, a login profile only) ------


@pytest.fixture
def claude_in_login_profile(tmp_path, monkeypatch):
    """HOME is a throwaway; `claude` is a fake found ONLY through ~/.bash_profile (login shell), as a real
    claude is on a host whose PATH comes from the login profile."""
    home = tmp_path / "home"
    binary = tmp_path / "hostbin"
    home.mkdir()
    binary.mkdir()
    claude = binary / "claude"
    claude.write_text('#!/bin/sh\necho "ATTACHED $*"\n', encoding="utf-8")
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
    (home / ".bash_profile").write_text('export PATH="%s:$PATH"\n' % binary, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    return tmp_path


@pytest.mark.skipif(sys.platform == "win32", reason="runs /bin/sh and bash")
def test_the_posix_host_command_reaches_a_claude_that_only_the_login_profile_puts_on_the_path(claude_in_login_profile):
    line = attach.attach_command((FAKE_SSH,), "box1", "posix", ID, backend_os="posix")

    done = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=30)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ATTACHED attach " + ID, (done.stdout, done.stderr)
    logged = json.loads((claude_in_login_profile / "ssh.log").read_text(encoding="utf-8").splitlines()[0])
    assert logged[:3] == ["-t", "box1", "--"]


@pytest.mark.skipif(sys.platform == "win32", reason="runs /bin/sh")
def test_the_windows_host_command_is_the_plain_claude_call_not_the_bootstrap(claude_in_login_profile, monkeypatch):
    """fake_ssh_windows plays the bootstrap for the constant powershell command only; any other command is
    run as it stands. The attach command must not be the bootstrap (it has no terminal)."""
    monkeypatch.setenv("PATH", str(claude_in_login_profile / "hostbin") + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_WIN_SHELL", "linux")
    line = attach.attach_command((FAKE_SSH_WINDOWS,), "winbox", "windows", ID, backend_os="posix")

    done = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=30)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ATTACHED attach " + ID, (done.stdout, done.stderr)
    logged = json.loads((claude_in_login_profile / "ssh.log").read_text(encoding="utf-8").splitlines()[0])
    assert logged == ["-t", "winbox", "--", "claude", "attach", ID]
    assert "-EncodedCommand" not in " ".join(logged)


# --- nothing out of a listing or a registry gets into the line -------------------------------


@pytest.mark.parametrize("alias", ["box1", "win-host.lan", "my_host", "A.b-C_1"])
def test_ordinary_aliases_are_accepted(alias):
    words = split(attach.attach_command(("ssh",), alias, "posix", ID, backend_os="posix"), "posix")
    assert words[1:4] == ["-t", alias, "--"]


@pytest.mark.parametrize("alias", [
    "", "-oProxyCommand=evil", "-x", "a b", "a;b", "$(id)", "`id`", "a'b", 'a"b', "a\nb", "a\x00b", "a/b", "a@b",
    "box1 -- id", "ünï",
])
@pytest.mark.parametrize("backend", ["posix", "windows"])
def test_an_alias_outside_the_registry_rule_is_refused(alias, backend):
    with pytest.raises(ValueError):
        attach.attach_command(("ssh",), alias, "posix", ID, backend_os=backend)


@pytest.mark.parametrize("session_id", [
    "", "3f9a1c2", "3f9a1c200", "3F9A1C20", "3f9a1c2g", "3f9a1c20; id", "3f9a1c20 ", "$(id)xx", "../../x/y",
    "3f9a1c20\n", "`id`", "'; id #", "name-with-name", None, 12345678,
])
@pytest.mark.parametrize("host_os", ["posix", "windows"])
def test_a_session_id_that_is_not_a_short_id_is_refused(session_id, host_os):
    with pytest.raises(ValueError):
        attach.attach_command(("ssh",), "box1", host_os, session_id, backend_os="posix")


@pytest.mark.parametrize("ssh", [(), [], ("",), ("ssh", ""), ("ssh", "a\nb"), ("ssh", "a\x00b"), ("ssh", "a\rb"), (None,), ("ssh", 3)])
def test_an_unusable_ssh_command_is_refused(ssh):
    with pytest.raises(ValueError):
        attach.attach_command(ssh, "box1", "posix", ID, backend_os="posix")


@pytest.mark.parametrize("kwargs", [{"host_os": "linux"}, {"host_os": ""}, {"host_os": None},
                                    {"backend_os": "linux"}, {"backend_os": ""}, {"backend_os": "nt"}])
def test_an_unknown_os_is_refused(kwargs):
    args = {"host_os": "posix", "backend_os": "posix", **kwargs}
    with pytest.raises(ValueError):
        attach.attach_command(("ssh",), "box1", args["host_os"], ID, backend_os=args["backend_os"])

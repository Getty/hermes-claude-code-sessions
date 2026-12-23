"""k76: a Windows host through the constant bootstrap (docs/architecture.md 7.2). Not exercised on Windows.

ssh is replaced by tests/fake_ssh_windows (see its docstring for the switches); it plays the
bootstrap side of the protocol in Python, with the program (bash -lc <script>) really run on this
machine: the recorded Git-Bash path of these tests is /bin/bash. tests/winboot.py holds the inverse
of subprocess.list2cmdline (the MS C runtime rules; verified here against list2cmdline and fixtures).

Names fixed by these tests (the worker takes them):
- `remote.Remote(host, ssh=..., os="posix"|"windows", bash=None|path)`; `Remote(host)` stays posix.
- `remote.WINDOWS_COMMAND`: the constant command after `--`
  (`powershell -NoProfile -NonInteractive -EncodedCommand <base64>`).
- Protocol, as in the survey prototype .dev/scratch/win-survey/transport2.py: the first stdin line
  is `<b64 exe> <b64 args> <b64 cwd or -> <marker>\\n` (tests/winboot.py: exe = the recorded bash,
  args = list2cmdline of `-lc <script> ...`, marker `hccs-<32 hex>`); at the end the bootstrap
  prints `\\n<marker> rc=<n>\\n`; rc comes from that trailer, not from ssh's exit code.
- The bootstrap prints no start marker: the script run by bash does, as on posix (so a login
  profile's output is dropped, too). The header's marker is also the trailer's marker.
- A call without trailer (cut connection, failed bootstrap) is a `RemoteError` with reason
  "unreachable" and ssh's stderr in `detail`; with ssh's "Permission denied" the reason is "auth".
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from fakes import msys_path, FAKE_SSH_WINDOWS_WORDS

TESTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TESTS))
import winboot  # noqa: E402

HOST = "win1"
BASH = "/bin/bash"
OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", HOST, "--"]


def remote_mod():
    from claude_code_sessions import remote

    return remote


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for var in ("FAKE_SSH_MODE", "FAKE_SSH_COLLAPSE", "FAKE_GIT_HKLM", "FAKE_GIT_HKCU"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("FAKE_WIN_SHELL", "cmd")
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.setenv("FAKE_SSH_HEADERS", str(tmp_path / "headers.log"))
    return home


def win_remote():
    return remote_mod().Remote(host=HOST, ssh=FAKE_SSH_WINDOWS_WORDS, os="windows", bash=BASH)


def calls(tmp_path):
    return [json.loads(line) for line in (tmp_path / "ssh.log").read_text().splitlines()]


def headers(tmp_path):
    return [winboot.decode_header(line) for line in (tmp_path / "headers.log").read_bytes().splitlines()]


def py(code, *args):
    return [sys.executable, "-c", code, *args]


ECHO_ARGV = "import sys,json;sys.stdout.buffer.write(json.dumps(sys.argv[1:],ensure_ascii=False).encode('utf-8'))"
TRAP = "Grüße 'a' \"b\" $HOME `x` & %PATH%"  # the quoting trap of the survey (checks2.py)
EXTRA = ["", "a b", "tail\\", 'q\\"q', "‘single’ “dq”", "^!<>|(); *?", "line1\nline2"]


# --- the helper itself ----------------------------------------------------------------------


def test_winboot_inverts_list2cmdline():
    import random

    rng = random.Random(7)
    alphabet = ["a", " ", '"', "\\", "'", "\t", "x", "$", "%", "&", "ä"]
    for _ in range(3000):
        argv = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 8))) for _ in range(rng.randint(1, 4))]
        assert winboot.split_command_line(subprocess.list2cmdline(argv)) == argv
    # the documented MS C runtime examples
    assert winboot.split_command_line('a b "c d" e\\"f "g\\\\" h') == ["a", "b", "c d", 'e"f', "g\\", "h"]
    assert winboot.split_command_line('"" x') == ["", "x"]
    assert winboot.split_command_line(r"C:\dir\file a\\b") == [r"C:\dir\file", r"a\\b"]


# --- the command ----------------------------------------------------------------------------


def test_remote_defaults_to_posix():
    r = remote_mod().Remote(host=HOST)
    assert r.os == "posix" and r.bash is None
    assert remote_mod().Remote(host=HOST, ssh=("x",), os="windows", bash=BASH).os == "windows"


def test_windows_command_after_dashdash_is_one_constant_for_every_call(tmp_path):
    m = remote_mod()
    r = win_remote()
    m.run(r, ["true"])
    m.run(r, py("print(1)"), cwd="~/sub dir", stdin="x")
    m.run(r, ["echo", "a'; rm -rf x", "$(id)", "`id`", "%PATH%", "&"], cwd="/tmp")
    proc = m.spawn(r, ["cat"], cwd="~")
    proc.stdin.close()
    proc.stdout.read()
    proc.wait()
    sent = calls(tmp_path)
    assert len(sent) == 4
    for words in sent:
        assert words[-7:-1] == OPTIONS, words
    assert len({words[-1] for words in sent}) == 1
    command = sent[0][-1]
    assert command == m.WINDOWS_COMMAND
    assert command.startswith("powershell -NoProfile -NonInteractive -EncodedCommand ")
    assert re.fullmatch(r"[A-Za-z0-9 +/=-]+", command), "must read the same under cmd, PowerShell and sh"
    assert len(command) < 8000, "cmd.exe takes 8191 characters"


def test_windows_call_sends_one_header_line_then_the_callers_stdin(tmp_path):
    done = remote_mod().run(win_remote(), py("import sys;sys.stdout.write(sys.stdin.read())"), stdin="line1\nline2\n")
    assert done.rc == 0 and done.out == "line1\nline2\n", done
    [(exe, args, _cwd, marker)] = headers(tmp_path)
    assert exe == BASH
    argv = winboot.split_command_line(args)
    assert argv[0] == "-lc"
    assert marker not in done.out and marker not in done.err


# --- output, exit code, stdin ---------------------------------------------------------------


@pytest.mark.parametrize("collapse", ["0", "1"])
def test_rc_comes_from_the_trailer_not_from_ssh(monkeypatch, collapse):
    monkeypatch.setenv("FAKE_SSH_COLLAPSE", collapse)  # "1": ssh itself only says 0 or 1
    done = remote_mod().run(win_remote(), py("import sys;print('out');sys.stderr.write('oops');sys.exit(5)"))
    assert done.rc == 5
    assert done.out == "out\n"
    assert done.err == "oops"


def test_rc_255_with_a_trailer_is_the_programs_not_sshs():
    done = remote_mod().run(win_remote(), py("import sys;sys.exit(255)"))
    assert done.rc == 255


def test_output_has_no_banner_no_login_output_no_marker_no_trailer(tmp_path, login_profile):
    login_profile("echo profile-noise-from-bash-login")
    done = remote_mod().run(win_remote(), py("import sys;sys.stdout.write('a\\nb\\n')"))
    [(_e, _a, _c, marker)] = headers(tmp_path)
    assert done.out == "a\nb\n"
    for text in (done.out, done.err):
        assert "banner" not in text and "profile-noise" not in text
        assert marker not in text and " rc=" not in text
    done = remote_mod().run(win_remote(), py("import sys;sys.stdout.write('x')"))  # no newline at the end
    assert done.out == "x"
    done = remote_mod().run(win_remote(), py("pass"))
    assert (done.rc, done.out) == (0, "")


def test_stdin_arrives_byte_exact():
    data = ("Grüße ✓\r\nzwei\n" * 500) + "\x00 ohne Zeilenende"
    code = "import sys;sys.stdout.write(sys.stdin.buffer.read().hex())"
    done = remote_mod().run(win_remote(), py(code), stdin=data)
    assert done.out == data.encode("utf-8").hex()


def test_no_stdin_means_the_program_reads_end_of_file():
    done = remote_mod().run(win_remote(), py("import sys;sys.stdout.write(repr(sys.stdin.buffer.read()))"))
    assert done.out == "b''"


# --- argv, cwd ------------------------------------------------------------------------------


def test_the_quoting_trap_and_edge_arguments_arrive_exactly_as_argv():
    sent = [TRAP, *EXTRA]
    done = remote_mod().run(win_remote(), py(ECHO_ARGV, *sent))
    assert done.rc == 0, done.err
    assert json.loads(done.out) == sent


def test_a_20000_character_argument_arrives_whole():
    sent = ["äx" * 10000, "after"]
    done = remote_mod().run(win_remote(), py(ECHO_ARGV, *sent))
    assert done.rc == 0, done.err
    assert json.loads(done.out) == sent


def test_the_program_is_bash_dash_lc_and_a_missing_program_is_rc_127(tmp_path):
    done = remote_mod().run(win_remote(), ["no-such-program-xyz"])
    assert done.rc == 127
    [(exe, args, _cwd, _m)] = headers(tmp_path)
    assert exe == BASH and winboot.split_command_line(args)[0] == "-lc"


def test_cwd_absolute_home_and_below_home(box):
    sub = box / "sub dir"
    sub.mkdir()
    m, r = remote_mod(), win_remote()
    code = "import os;print(os.path.realpath(os.getcwd()))"
    for cwd, want in ((str(sub), sub), ("~", box), ("~/sub dir", sub)):
        done = m.run(r, py(code), cwd=cwd)
        assert done.out.strip() == os.path.realpath(want), (cwd, done)
    assert m.run(r, py(code)).out.strip() == os.path.realpath(box)


# --- spawn ----------------------------------------------------------------------------------


def test_spawn_streams_lines_and_never_shows_the_trailer(tmp_path):
    code = ("import sys\n"
            "for line in iter(sys.stdin.buffer.readline, b''):\n"
            "    sys.stdout.buffer.write(b'echo:' + line); sys.stdout.buffer.flush()\n"
            "sys.stdout.write('tail without newline')\n")
    proc = remote_mod().spawn(win_remote(), py(code), cwd="~")
    timer = __import__("threading").Timer(20, proc.kill)
    timer.start()
    try:
        for line in ("Grüße ✓ 'a' \"b\" %PATH%\n", "zwei\n"):
            proc.stdin.write(line)
            proc.stdin.flush()
            assert proc.stdout.readline() == "echo:" + line  # live: before stdin is closed
        proc.stdin.close()
        rest = proc.stdout.read()
        proc.wait()
    finally:
        timer.cancel()
    [(_e, _a, _c, marker)] = headers(tmp_path)
    # a live line stream may give the last, unterminated line its "\n"; the trailer itself never shows
    assert rest in ("tail without newline", "tail without newline\n")
    assert marker not in rest and " rc=" not in rest and "banner" not in rest


def test_spawn_iteration_gives_the_lines_only(tmp_path):
    proc = remote_mod().spawn(win_remote(), py("print('a');print('b')"))
    proc.stdin.close()
    assert list(proc.stdout) == ["a\n", "b\n"]
    proc.wait()


# --- failures -------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["cut", "notrailer", "bootfail"])
def test_a_missing_trailer_is_an_error_never_rc_0(monkeypatch, mode):
    monkeypatch.setenv("FAKE_SSH_MODE", mode)
    with pytest.raises(remote_mod().RemoteError) as caught:
        remote_mod().run(win_remote(), py("print('looks fine')"))
    assert caught.value.host == HOST and caught.value.reason == "unreachable"
    if mode == "bootfail":
        assert "hccs: boom" in caught.value.detail
    if mode == "cut":
        assert "Broken pipe" in caught.value.detail


def test_ssh_failures_stay_what_they_were(monkeypatch):
    monkeypatch.setenv("FAKE_SSH_MODE", "auth")
    with pytest.raises(remote_mod().RemoteError) as caught:
        remote_mod().run(win_remote(), ["true"])
    assert caught.value.reason == "auth"
    monkeypatch.setenv("FAKE_SSH_MODE", "hang")
    with pytest.raises(remote_mod().RemoteError) as caught:
        remote_mod().run(win_remote(), ["true"], timeout=1)
    assert caught.value.reason == "timeout"


# --- k76 review round 1: empty lines, NUL, the bootstrap text -------------------------------

BLANKS_CODE = "import sys;sys.stdout.write('a\\n\\n\\nb\\n\\n')"
BLANKS = ["a\n", "\n", "\n", "b\n", "\n"]  # empty lines in the middle and at the end


def spawn_blanks():
    proc = remote_mod().spawn(win_remote(), py(BLANKS_CODE))
    proc.stdin.close()
    return proc


def test_run_keeps_empty_lines_in_the_middle_and_at_the_end():
    done = remote_mod().run(win_remote(), py(BLANKS_CODE))
    assert (done.rc, done.out) == (0, "".join(BLANKS))


def test_spawn_iteration_loses_no_empty_line():
    proc = spawn_blanks()
    assert list(proc.stdout) == BLANKS
    proc.wait()


def test_spawn_readline_loses_no_empty_line():
    proc = spawn_blanks()
    got = [proc.stdout.readline() for _ in BLANKS]
    assert got == BLANKS
    assert proc.stdout.readline() == ""
    proc.wait()


@pytest.mark.parametrize("size", [1, 2, 3, 100])
def test_spawn_read_n_loses_no_empty_line(size):
    proc = spawn_blanks()
    text = ""
    while True:
        chunk = proc.stdout.read(size)
        if not chunk:
            break
        text += chunk
    assert text == "".join(BLANKS)
    proc.wait()


def test_spawn_read_loses_no_empty_line():
    proc = spawn_blanks()
    assert proc.stdout.read() == "".join(BLANKS)
    proc.wait()


@pytest.mark.parametrize("where", ["argument", "cwd"])
@pytest.mark.parametrize("call", ["run", "spawn"])
def test_a_nul_in_an_argument_or_the_cwd_is_a_value_error_before_anything_is_sent(tmp_path, where, call):
    # posix today: run and spawn both raise ValueError ("embedded null byte") before ssh starts.
    argv, cwd = (["echo", "a\0b"], None) if where == "argument" else (["echo", "x"], "/tmp/a\0b")
    with pytest.raises(ValueError):
        getattr(remote_mod(), call)(win_remote(), argv, cwd=cwd)
    log = tmp_path / "ssh.log"
    assert not log.exists() or log.read_text() == ""
    assert not (tmp_path / "headers.log").exists()


def decoded_bootstrap():
    import base64

    prefix = "powershell -NoProfile -NonInteractive -EncodedCommand "
    command = remote_mod().WINDOWS_COMMAND
    assert command.startswith(prefix)
    return base64.b64decode(command[len(prefix):]).decode("utf-16-le")


def test_the_bootstrap_turns_progress_off_before_anything_else():
    # PowerShell writes progress records (CLIXML) to the output of a non-interactive run; they
    # would land in the program's output. So the preference is the first statement.
    script = decoded_bootstrap()
    found = re.search(r"\$ProgressPreference\s*=\s*['\"]SilentlyContinue['\"]", script)
    assert found, "the bootstrap must set $ProgressPreference = 'SilentlyContinue'"
    before = [ln for ln in script[:found.start()].splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert before == [], "statements before the progress line: %r" % before


def test_the_bootstrap_sets_utf8_output_before_it_starts_the_program():
    # reg.exe and the program write in the console code page (CP437 on a default Windows); the
    # reader decodes UTF-8, so a non-ASCII path or output breaks unless the encoding is set first.
    script = decoded_bootstrap()
    found = re.search(r"\[Console\]::OutputEncoding\s*=\s*\[(?:System\.)?Text\.UTF8Encoding\]", script)
    assert found, "the bootstrap must set [Console]::OutputEncoding to UTF-8"
    started = script.index("Process]::Start")
    assert found.start() < started, "the encoding must be set before the program starts"


def test_the_bootstrap_sets_nothing_in_the_environment_of_the_program():
    # k77 step 7 (reverses the step-2/3 tests that wanted HOME, MSYS_NO_PATHCONV and MSYS2_ARG_CONV_EXCL
    # set here): `claude --bg` hands the start to a daemon that keeps the environment of the first
    # --bg, so a variable set here reached every later session, hand-started ones too. The bootstrap
    # leaves the environment of every program as it found it; the HOME the plugin's own scripts need
    # is set inside Git-Bash's reader (below). No reason found to set anything.
    script = decoded_bootstrap()
    assert not re.search(r"\bEnvironment(?:Variables)?\b", script), "the bootstrap must not touch the environment"
    for name in ("MSYS_NO_PATHCONV", "MSYS2_ARG_CONV_EXCL"):
        assert name not in script, name
    assert not re.search(r"\bHOME\b\s*['\"]?\]\s*=", script), "no HOME assignment"
    assert "env:" not in script.lower(), (
        "the bootstrap must not use $env: or the Env: drive at all (e.g. $env:HOME=..., Set-Item Env:HOME): the claude --bg daemon keeps the "
        "environment of whoever starts it first, so a variable set here reaches every later session"
    )


def test_the_bash_reader_has_no_backslash_and_no_nul():
    # it is the only text on bash's Windows command line: MSYS and list2cmdline must agree on it
    assert "\\" not in remote_mod().BASH_READER and "\0" not in remote_mod().BASH_READER


def test_a_script_run_by_git_bash_sees_the_profile_as_home_even_when_the_user_set_another(tmp_path, box, monkeypatch):
    # k77 step 7: the reader sets HOME = the profile (USERPROFILE, converted by Git-Bash's cygpath), so
    # the plugin's `~/.claude.json`, hook folder and every `~` agree with Claude Code. The fake gives
    # the program USERPROFILE=C:\\Users\\jo (cygpath -u maps it to this machine's profile) and, as a user
    # who set HOME elsewhere, HOME=FAKE_USER_HOME.
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    monkeypatch.setenv("FAKE_USER_HOME", str(decoy))
    done = remote_mod().run(win_remote(), ["bash", "-c", 'printf "%s" "$HOME"'])
    assert (done.rc, done.out) == (0, msys_path(box)), done


def test_a_script_run_by_git_bash_sees_the_profile_as_home_when_the_user_set_none(box):
    done = remote_mod().run(win_remote(), ["bash", "-c", 'printf "%s" "$HOME"'])
    assert (done.rc, done.out) == (0, msys_path(box)), done


def test_home_is_the_profile_in_a_script_with_a_cwd_and_stdin_too(tmp_path, box, monkeypatch):
    # the reader sets HOME before the caller's script runs, and the caller's stdin is untouched by it
    monkeypatch.setenv("FAKE_USER_HOME", str(tmp_path))
    done = remote_mod().run(win_remote(), ["bash", "-c", 'printf "%s:" "$HOME"; cat'], cwd="~", stdin="data")
    assert (done.rc, done.out) == (0, "%s:data" % msys_path(box)), done


def test_run_native_starts_the_program_in_the_given_folder_with_the_environment_as_it_is(tmp_path, monkeypatch):
    # k77 step 7: the native start of `claude --bg` goes through run_native with a cwd (new keyword
    # `cwd`, a folder or "~"/"~/x" as for run). The program's environment is the host's: the user's
    # HOME stays (the fake's FAKE_USER_HOME), and none of the MSYS switches is added.
    work = tmp_path / "work"
    work.mkdir()
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    monkeypatch.setenv("FAKE_USER_HOME", str(decoy))
    for name in ("MSYS_NO_PATHCONV", "MSYS2_ARG_CONV_EXCL"):
        monkeypatch.delenv(name, raising=False)
    code = ("import os,json,sys;print(json.dumps([os.getcwd(),os.environ.get('HOME'),"
            "os.environ.get('MSYS_NO_PATHCONV'),os.environ.get('MSYS2_ARG_CONV_EXCL')]))")
    done = remote_mod().run_native(win_remote(), py(code), cwd=str(work))
    assert done.rc == 0, done
    assert json.loads(done.out.splitlines()[-1]) == [str(work), str(decoy), None, None]
    [h] = headers(tmp_path)
    assert h[0] == sys.executable and h[2] == str(work), h


# Verb-Noun cmdlets the bootstrap may use, each with the reason. None needed today: it works
# on .NET types, so no module has to load (loading is slow and may print progress).
CMDLET_EXCEPTIONS = {}


def test_the_bootstrap_uses_no_verb_noun_cmdlet():
    script = decoded_bootstrap()
    used = set(re.findall(r"\b[A-Z][a-z]+-[A-Z][A-Za-z]+\b", script))
    assert used - set(CMDLET_EXCEPTIONS) == set()

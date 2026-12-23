"""tests/fakes.py: how the fakes pick their launcher and their bash per platform (card k107).

Both platforms' branches are played here on any platform by monkeypatching
`sys.platform` (the helper reads it at call time): the `windows` and `linux` fixtures, with folders under
tmp_path standing for the install of Git for Windows. A test that touches the real file system in a POSIX
way (execute bits, a real symlink) carries `posix_only`. The playing shows the choice the helper makes;
what a real Windows machine does with it shows in a run there.
"""
import base64
import os
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import fakes


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("HCCS_TEST_BASH", raising=False)


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("HCCS_TEST_BASH", raising=False)


def make_git(root, *, with_bash=("bin", "bash.exe")):
    """A tree like Git for Windows': cmd/git.exe and bash.exe where `with_bash` says."""
    (root / "cmd").mkdir(parents=True)
    (root / "cmd" / "git.exe").write_bytes(b"MZ")
    if with_bash:
        bash = root.joinpath(*with_bash)
        bash.parent.mkdir(parents=True, exist_ok=True)
        bash.write_bytes(b"MZ")
        return str(bash)
    return None


def git_on_path(monkeypatch, root):
    monkeypatch.setattr(fakes.shutil, "which", lambda name: str(root / "cmd" / "git.exe") if name == "git" else None)


# ---- the ssh words ----------------------------------------------------------------------------


def test_off_windows_the_ssh_words_are_the_script_itself(linux):
    assert fakes.ssh_words("/x/fake_ssh") == ("/x/fake_ssh",)


def test_the_fake_ssh_words_end_in_the_script_of_this_folder():
    assert fakes.FAKE_SSH_WORDS[-1] == str(fakes.FAKE_SSH) == str(Path(fakes.__file__).parent / "fake_ssh")


def test_on_windows_the_ssh_words_start_the_script_with_the_running_python(windows):
    assert fakes.ssh_words("C:\\t\\fake_ssh") == (sys.executable, "C:\\t\\fake_ssh")


def test_the_ssh_command_setting_survives_backslashes_in_yaml(tmp_path):
    from ruamel.yaml import YAML

    words = ("C:\\Program Files\\Python\\python.exe", "C:\\repo\\tests\\fake_ssh")
    text = "ssh_command: %s\n" % fakes.ssh_command_setting(words)
    assert YAML(typ="safe").load(text)["ssh_command"] == list(words)
    assert json.loads(fakes.ssh_command_setting(words)) == list(words)


# ---- the bash of the fake remote --------------------------------------------------------------


def test_off_windows_there_is_no_git_bash_to_find(linux):
    assert fakes.git_bash() is None
    assert fakes.shell_words("echo hi") == ["sh", "-c", "echo hi"]


def test_the_env_override_comes_first(windows, monkeypatch, tmp_path):
    bash = tmp_path / "mine" / "bash.exe"
    bash.parent.mkdir()
    bash.write_bytes(b"MZ")
    git_on_path(monkeypatch, tmp_path / "git")
    make_git(tmp_path / "git")
    monkeypatch.setenv("HCCS_TEST_BASH", str(bash))
    assert fakes.git_bash() == str(bash)


@pytest.mark.parametrize("where", [("Windows", "System32", "bash.exe"), ("Windows", "Sysnative", "bash.exe"),
                                   ("Program Files", "WindowsApps", "bash.exe"), ("Windows", "System32", "wsl.exe")])
def test_the_wsl_launcher_is_never_taken_from_the_env(windows, monkeypatch, tmp_path, where):
    launcher = tmp_path.joinpath(*where)
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(b"MZ")
    monkeypatch.setenv("HCCS_TEST_BASH", str(launcher))
    assert fakes.git_bash() is None


def test_a_missing_env_file_is_no_bash_and_does_not_fall_back_silently(windows, monkeypatch, tmp_path):
    git_on_path(monkeypatch, tmp_path / "git")
    make_git(tmp_path / "git")
    monkeypatch.setenv("HCCS_TEST_BASH", str(tmp_path / "nowhere" / "bash.exe"))
    assert fakes.git_bash() is None


@pytest.mark.parametrize("rel", [("bin", "bash.exe"), ("usr", "bin", "bash.exe")])
def test_git_for_windows_next_to_git_on_the_path_is_found(windows, monkeypatch, tmp_path, rel):
    expected = make_git(tmp_path / "Git", with_bash=rel)
    git_on_path(monkeypatch, tmp_path / "Git")
    assert fakes.git_bash() == expected


def test_git_in_mingw64_bin_finds_the_bash_two_levels_up(windows, monkeypatch, tmp_path):
    root = tmp_path / "Git"
    expected = make_git(root)
    (root / "mingw64" / "bin").mkdir(parents=True)
    (root / "mingw64" / "bin" / "git.exe").write_bytes(b"MZ")
    monkeypatch.setattr(fakes.shutil, "which", lambda name: str(root / "mingw64" / "bin" / "git.exe"))
    assert fakes.git_bash() == expected


def test_no_git_on_the_path_is_no_bash(windows, monkeypatch):
    monkeypatch.setattr(fakes.shutil, "which", lambda name: None)
    assert fakes.git_bash() is None


def test_the_shell_of_the_fake_remote_on_windows_is_that_bash_with_c(windows, monkeypatch, tmp_path):
    bash = make_git(tmp_path / "Git")
    git_on_path(monkeypatch, tmp_path / "Git")
    assert fakes.shell_words("echo hi") == [bash, "-c", "echo hi"]


def test_without_bash_the_fake_remote_says_why_it_cannot_run(windows, monkeypatch):
    monkeypatch.setattr(fakes.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="needs Git for Windows bash for the fake remote"):
        fakes.shell_words("echo hi")


def test_the_fake_ssh_itself_refuses_with_that_reason_when_it_has_no_bash(tmp_path):
    """The script, played as on Windows: tests/fake_ssh with no bash to find exits 127 and says why."""
    shim = tmp_path / "shim.py"
    shim.write_text("import json, os, pathlib, runpy, shutil, stat, subprocess, sys, time\n"
                    "shutil.which = lambda name: None\n"
                    "sys.platform = 'win32'\nsys.argv = ['fake_ssh', 'box1', 'true']\n"
                    "runpy.run_path(%r, run_name='__main__')\n" % str(fakes.FAKE_SSH))
    env = {"PATH": ""}
    if "SYSTEMROOT" in os.environ:   # a Python on Windows does not start without it
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    done = subprocess.run([sys.executable, str(shim)], capture_output=True, text=True, timeout=30, env=env)
    assert done.returncode == 127, done.stderr
    assert "needs Git for Windows bash for the fake remote" in done.stderr


def test_without_bash_a_windows_run_stops_at_once_with_the_one_message(windows, monkeypatch):
    monkeypatch.setattr(fakes.shutil, "which", lambda name: None)
    with pytest.raises(pytest.exit.Exception) as stop:
        fakes.stop_without_bash()
    assert stop.value.returncode == 2
    assert str(stop.value) == fakes.NO_BASH_STOP
    assert "HCCS_TEST_BASH" in fakes.NO_BASH_STOP and "Git for Windows" in fakes.NO_BASH_STOP


def test_the_stop_names_the_bash_that_is_refused_too(windows, monkeypatch, tmp_path):
    launcher = tmp_path / "Windows" / "System32" / "bash.exe"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(b"MZ")
    monkeypatch.setenv("HCCS_TEST_BASH", str(launcher))
    monkeypatch.setattr(fakes.shutil, "which", lambda name: None)
    with pytest.raises(pytest.exit.Exception):
        fakes.stop_without_bash()


def test_with_a_bash_a_windows_run_goes_on(windows, monkeypatch, tmp_path):
    make_git(tmp_path / "Git")
    git_on_path(monkeypatch, tmp_path / "Git")
    fakes.stop_without_bash()


def test_off_windows_no_bash_is_asked_for(linux, monkeypatch):
    monkeypatch.setattr(fakes.shutil, "which", lambda name: None)
    fakes.stop_without_bash()


def test_the_session_start_of_the_tests_makes_that_stop(windows, monkeypatch):
    import conftest

    monkeypatch.setattr(fakes.shutil, "which", lambda name: None)
    with pytest.raises(pytest.exit.Exception, match="HCCS_TEST_BASH"):
        conftest.pytest_sessionstart(None)


def test_posix_only_carries_its_reason_and_skips_on_windows_only(monkeypatch):
    mark = fakes.posix_only("Unix mode bits")
    assert mark.kwargs["reason"] == "POSIX only: Unix mode bits"
    assert mark.args[0] == (sys.platform == "win32")


# ---- how a fake Windows host starts the recorded program ---------------------------------------


def test_off_windows_a_program_is_started_as_it_is(linux, tmp_path):
    script = tmp_path / "gitbash"
    script.write_text("#!/bin/bash\n")
    assert fakes.launch_words(str(script)) == [str(script)]
    assert fakes.launch_words("/bin/bash") == ["/bin/bash"]


def test_on_windows_a_script_goes_through_git_bash_and_the_recorded_bin_bash_is_that_bash(windows, monkeypatch, tmp_path):
    bash = make_git(tmp_path / "Git")
    git_on_path(monkeypatch, tmp_path / "Git")
    script = tmp_path / "gitbash"
    script.write_text("#!/bin/bash\nexit 0\n")
    exe = tmp_path / "real.exe"
    exe.write_bytes(b"MZ\x90")
    assert fakes.launch_words(str(script)) == [bash, str(script)]
    assert fakes.launch_words("/bin/bash") == [bash]
    assert fakes.launch_words(str(exe)) == [str(exe)]
    assert fakes.launch_words("reg") == ["reg"]


# ---- files a shell reads ----------------------------------------------------------------------


def test_msys_path_spells_a_drive_the_way_git_bash_reads_it(windows):
    assert fakes.msys_path("C:\\Users\\jo\\bin") == "/c/Users/jo/bin"
    assert fakes.msys_path("c:/x") == "/c/x"
    assert fakes.msys_path("/already/posix") == "/already/posix"
    assert fakes.profile_path_line("D:\\bin") == 'export PATH="/d/bin:$PATH"\n'


def test_off_windows_a_path_stays_as_it_is():
    assert fakes.msys_path("/tmp/x") == "/tmp/x"
    assert fakes.profile_path_line("/tmp/bin") == 'export PATH="/tmp/bin:$PATH"\n'


def test_write_lf_writes_no_carriage_return_whatever_the_text_holds(tmp_path):
    f = fakes.write_lf(tmp_path / "x", "a\nb\n")
    assert f.read_bytes() == b"a\nb\n"


def test_write_script_writes_lf_only(tmp_path):
    f = fakes.write_script(tmp_path / "prog", "#!/bin/sh\necho hi\n")
    assert f.read_bytes() == b"#!/bin/sh\necho hi\n"


@fakes.posix_only("execute bits are Unix mode bits")
def test_write_script_makes_it_executable(tmp_path):
    f = fakes.write_script(tmp_path / "prog", "#!/bin/sh\necho hi\n")
    assert f.stat().st_mode & 0o111 == 0o111


def test_on_windows_a_python_shebang_names_the_running_python_in_git_bash_form(windows, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", "C:\\Python\\python.exe")
    f = fakes.write_script(tmp_path / "prog", "#!/usr/bin/env python3\nprint(1)\n")
    assert f.read_bytes() == b"#!/c/Python/python.exe\nprint(1)\n"
    g = fakes.write_script(tmp_path / "prog2", "#!C:\\Hermes\\venv\\python.exe\nprint(2)\n")
    assert g.read_bytes() == b"#!/c/Hermes/venv/python.exe\nprint(2)\n"
    h = fakes.write_script(tmp_path / "prog3", "#!/bin/sh\necho hi\n")
    assert h.read_bytes() == b"#!/bin/sh\necho hi\n"


# ---- the contract tests' Hermes ----------------------------------------------------------------


def test_off_windows_the_probe_runs_in_the_venv_of_make_dev_env(linux):
    assert fakes.hermes_python() == fakes.REPO / ".dev" / "venv" / "bin" / "python"


def test_on_windows_the_probe_runs_in_the_running_python_unless_the_repo_has_its_own_venv(windows, monkeypatch, tmp_path):
    monkeypatch.setattr(fakes, "REPO", tmp_path)
    assert fakes.hermes_python() == Path(sys.executable)
    assert fakes.hermes_missing_reason() is None
    assert fakes.hermes_cwd() == tmp_path   # no Hermes checkout: Hermes comes through PYTHONPATH
    own = tmp_path / ".dev" / "venv" / "Scripts" / "python.exe"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"MZ")
    (tmp_path / ".dev" / "hermes-agent").mkdir()
    assert fakes.hermes_python() == own
    assert fakes.hermes_cwd() == tmp_path / ".dev" / "hermes-agent"


def test_off_windows_a_missing_venv_stays_a_failure_that_names_make_dev_env(linux, monkeypatch, tmp_path):
    monkeypatch.setattr(fakes, "REPO", tmp_path)
    assert "make dev-env" in fakes.hermes_missing_reason()
    assert fakes.hermes_cwd() == tmp_path / ".dev" / "hermes-agent"   # as before: the probe's start then fails


@fakes.posix_only("a real symlink needs a privilege on Windows")
def test_link_package_makes_a_symlink(tmp_path):
    target = tmp_path / "pkg"
    target.mkdir()
    (target / "a.py").write_text("x")
    fakes.link_package(tmp_path / "link", target)
    assert (tmp_path / "link").is_symlink() and (tmp_path / "link" / "a.py").read_text() == "x"


def test_on_windows_without_the_symlink_privilege_a_junction_then_a_copy(windows, monkeypatch, tmp_path):
    target = tmp_path / "pkg"
    (target / "__pycache__").mkdir(parents=True)
    (target / "a.py").write_text("x")
    asked = []

    def no_symlink(self, *a, **kw):
        raise OSError(1314, "A required privilege is not held by the client")

    def no_junction(cmd, **kw):
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, b"", b"")

    monkeypatch.setattr(Path, "symlink_to", no_symlink)
    monkeypatch.setattr(fakes.subprocess, "run", no_junction)
    fakes.link_package(tmp_path / "link", target)
    assert asked and asked[0][:4] == ["cmd", "/c", "mklink", "/J"], asked
    assert (tmp_path / "link" / "a.py").read_text() == "x" and not (tmp_path / "link" / "__pycache__").exists()


def test_off_windows_a_failing_symlink_is_not_papered_over(linux, monkeypatch, tmp_path):
    def no_symlink(self, *a, **kw):
        raise OSError(1, "no")

    monkeypatch.setattr(Path, "symlink_to", no_symlink)
    with pytest.raises(OSError):
        fakes.link_package(tmp_path / "link", tmp_path)


# ---- what the Windows run of card k127 showed, played here ------------------------------------------


def test_a_test_home_is_made_in_a_clone_without_dev(tmp_path):
    home = fakes.new_test_home(tmp_path / ".dev", "scan-")

    assert home.is_dir() and home.parent == tmp_path / ".dev" / "test-homes" and home.name.startswith("scan-")


# The fake Windows host, run as on Windows: HOME is `C:\\...` there (on this machine a folder of that very
# name). Git-Bash's `cygpath -u` answers in `/c/...` form, so its stand-in must too.
AS_WINDOWS = ("import os, runpy, shutil, subprocess, sys; sys.platform = 'win32'; "
              "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')")


@fakes.colon_names()
def test_cygpath_of_the_fake_windows_host_answers_in_posix_form_for_a_windows_home(tmp_path):
    home = "C:\\t\\home"
    (tmp_path / home).mkdir()
    env = dict(os.environ, HOME=home, HCCS_TEST_BASH=shutil.which("bash"), FAKE_WIN_SHELL="cmd")
    b64 = lambda text: base64.b64encode(text.encode()).decode()
    args = subprocess.list2cmdline(["-c", 'cygpath -u "$USERPROFILE"'])
    header = "%s %s - hccs-%s\n" % (b64("/bin/bash"), b64(args), "0" * 32)

    done = subprocess.run([sys.executable, "-c", AS_WINDOWS, str(fakes.FAKE_SSH_WINDOWS), "win1", "--",
                           "powershell -NoProfile -NonInteractive -EncodedCommand AAAA"],
                          input=header, capture_output=True, text=True, cwd=tmp_path, env=env, timeout=60)

    assert "\n/c/t/home\n" in done.stdout, (done.stdout, done.stderr)

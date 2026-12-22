"""k126: any OSError when the ssh_command is started is RemoteError("unreachable", "cannot start …")."""
import errno
import subprocess

import pytest

from claude_code_sessions import remote
from fakes import posix_only

WINDOWS = dict(os="windows", bash="C:/Git/bin/bash.exe")
CALLS = {
    "run": lambda r: remote.run(r, ["true"]),
    "run_raw": lambda r: remote.run_raw(r, "true"),
    "spawn": lambda r: remote.spawn(r, ["true"]),
    "run_windows": lambda r: remote.run(remote.Remote(host=r.host, ssh=r.ssh, **WINDOWS), ["true"]),
    "run_native": lambda r: remote.run_native(remote.Remote(host=r.host, ssh=r.ssh, **WINDOWS), ["x"]),
    "spawn_windows": lambda r: remote.spawn(remote.Remote(host=r.host, ssh=r.ssh, **WINDOWS), ["true"]),
}


def refused(call, ssh):
    with pytest.raises(remote.RemoteError) as caught:
        CALLS[call](remote.Remote(host="box1", ssh=(str(ssh),)))
    assert caught.value.reason == "unreachable"
    assert caught.value.detail.startswith("cannot start %s" % ssh), caught.value.detail


@posix_only("a file without the execute bit")
@pytest.mark.parametrize("call", sorted(CALLS))
def test_a_file_that_may_not_be_executed(tmp_path, call):
    ssh = tmp_path / "ssh"
    ssh.write_text("#!/bin/sh\n", encoding="utf-8")
    ssh.chmod(0o644)
    refused(call, ssh)


@pytest.mark.parametrize("call", sorted(CALLS))
def test_any_other_os_error_of_the_start(monkeypatch, call):
    """Such as Windows' 193 "not a valid Win32 application" (ENOEXEC)."""
    def fails(*args, **kwargs):
        raise OSError(errno.ENOEXEC, "Exec format error")

    monkeypatch.setattr(subprocess, "Popen", fails)
    refused(call, "ssh")

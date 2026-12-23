"""k161: Windows' `ssh.exe` never ends after its own failure while its stderr is a pipe.

Seen with OpenSSH_9.5p2 for Windows: a refused login, a refused connection and an unknown host print their
message, then the process stays. With a file for stderr it exits 255 at once. The plugin then reported
"timeout" after the whole wait, whatever had happened.

The stand-in does just that on every platform: it says why it failed and, if fd 2 is a pipe, does not end.
"""
import time

import pytest

from claude_code_sessions import messenger, remote
from fakes import ssh_words, write_script

HANG_S = 60   # how long the stand-in stays on a pipe; far past every bound below

FAKE_SSH = """#!/usr/bin/env python3
import os, stat, sys, time
os.write(2, b%(said)r)
if stat.S_ISFIFO(os.fstat(2).st_mode):
    time.sleep(%(hang)d)
sys.exit(255)
"""

FAILURES = [
    pytest.param("box1: Permission denied (publickey).\n", "auth", id="auth"),
    pytest.param("ssh: connect to host box1 port 22: Connection refused\n", "unreachable", id="refused"),
]


def failing_remote(tmp_path, said):
    script = write_script(tmp_path / "ssh", FAKE_SSH % {"said": said, "hang": HANG_S})
    return remote.Remote(host="box1", ssh=ssh_words(script))


@pytest.mark.parametrize("said, reason", FAILURES)
def test_a_failed_ssh_is_reported_by_its_reason_not_as_a_timeout(tmp_path, said, reason):
    box = failing_remote(tmp_path, said)
    started = time.monotonic()

    with pytest.raises(remote.RemoteError) as failed:
        remote.run(box, ["true"], timeout=20)

    assert failed.value.reason == reason, failed.value
    assert said.strip() in failed.value.detail, failed.value
    assert time.monotonic() - started < 10, "waited for an ssh that had already failed"


@pytest.mark.parametrize("said, reason", FAILURES)
def test_a_messenger_whose_ssh_fails_ends_at_once_and_says_why(tmp_path, said, reason):
    box = failing_remote(tmp_path, said)

    handle = messenger.start_delivery(box, "worker", "hello", command="claude", timeout_s=40)
    try:
        delivery = handle.wait(10)
        assert delivery is not None, "still waiting for an ssh that had already failed"
        assert (delivery.sent, delivery.unknown) == (False, False), delivery   # nothing left this machine
        assert said.strip() in (delivery.error or ""), delivery
    finally:
        handle.close()

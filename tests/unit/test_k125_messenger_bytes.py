"""k125: the messenger's stream-json line reaches ssh ending in "\\n" alone.

On Windows the text layer of a Popen's stdin writes "\\r\\n" for every "\\n". The test gives a real child
process such a text layer (newline="\\r\\n") and reads the bytes that arrived. No ssh, no Claude Code.

Not exercised on Windows.
"""
import io
import json
import subprocess
import sys
import tempfile

CHILD = "import sys; open(sys.argv[1], 'wb').write(sys.stdin.buffer.readline() + sys.stdin.buffer.read(0))"


def test_the_user_line_ends_with_lf_only(tmp_path, monkeypatch):
    from claude_code_sessions import messenger
    from claude_code_sessions.remote import Remote

    received = tmp_path / "received"
    started = []

    def spawn(remote, argv, **kwargs):
        err = tempfile.TemporaryFile()   # as `remote.spawn` gives it: stderr is a binary file (k161)
        proc = subprocess.Popen([sys.executable, "-c", CHILD, str(received)], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8")
        proc.stderr = err
        proc.stdin = io.TextIOWrapper(proc.stdin.detach(), encoding="utf-8", errors="replace", newline="\r\n")
        started.append(proc)
        return proc

    monkeypatch.setattr(messenger._remote, "spawn", spawn)
    handle = messenger.start_delivery(Remote(host="box1"), "demo-target", "Grüße 🚀\nzwei\r\ndrei \ud800",
                                      command="claude", timeout_s=20)
    try:
        started[0].wait(20)
        got = received.read_bytes()
    finally:
        handle.close()
        started[0].kill()
        started[0].wait(10)
    assert got.endswith(b"}\n") and not got.endswith(b"\r\n") and b"\r" not in got and got.count(b"\n") == 1
    content = json.loads(got.decode("utf-8"))["message"]["content"]
    assert "Grüße 🚀\nzwei\r\ndrei ?" in content

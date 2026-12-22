"""k95: one spool file that cannot be parsed is skipped, the others are still listed, and the skip is
logged once, not on every poll. `pending` runs through tests/fake_ssh with HOME in tmp_path.

Bytes that are no UTF-8 are not covered (card decision).
"""
import json
import logging
import uuid

import pytest

from claude_code_sessions import permissions
from claude_code_sessions.remote import Remote
from fakes import FAKE_SSH_WORDS

SID = "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"


@pytest.fixture
def spool(tmp_path, monkeypatch):
    home = tmp_path / "home"
    path = home / ".local" / "state" / "hermes-claude-code-sessions" / "spool"
    path.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    return path


def body(command="make test"):
    return json.dumps({"received_at": "2026-01-01T00:00:00Z", "session_id": SID, "tool_name": "Bash",
                       "tool_input": {"command": command}})


def listed():
    return [r.id for r in permissions.pending(Remote(host="box1", ssh=FAKE_SSH_WORDS))]


DEEP = "[" * 500_000 + "]" * 500_000
BAD = {
    "deeply_nested": ('{"session_id":"%s","tool_name":"Bash","tool_input":{"command":%s}}' % (SID, DEEP)).encode(),
    "nul_byte": b'{"tool_name":"Ba\x00sh"}',
    "array": b"[1,2]",
    "string": b'"x"',
    "number": b"7",
    "half_written": b'{"session_id":',
    "empty": b"",
}


@pytest.mark.parametrize("kind", sorted(BAD))
def test_a_bad_file_is_skipped_and_the_others_are_listed(spool, kind):
    (spool / "a-bad.req").write_bytes(BAD[kind])            # sorted before the good one
    (spool / "b-good.req").write_text(body(), encoding="utf-8")
    assert listed() == ["b-good"]


@pytest.mark.parametrize("kind", sorted(BAD))
def test_a_skipped_bad_file_is_logged_once_not_on_every_poll(spool, caplog, kind):
    caplog.set_level(logging.DEBUG, logger="claude_code_sessions")
    name = "a-bad-%s" % uuid.uuid4().hex[:8]               # a new name: "once" may be remembered per process
    (spool / (name + ".req")).write_bytes(BAD[kind])
    (spool / "b-good.req").write_text(body(), encoding="utf-8")
    for _poll in range(4):
        assert listed() == ["b-good"]
    named = [r.getMessage() for r in caplog.records if name in r.getMessage()]
    assert len(named) == 1, "%d log lines name the skipped file: %s" % (len(named), named[:3])


def test_good_files_are_not_logged_as_skipped(spool, caplog):
    """Pin (green)."""
    caplog.set_level(logging.DEBUG, logger="claude_code_sessions")
    (spool / "b-good-quiet.req").write_text(body(), encoding="utf-8")
    assert listed() == ["b-good-quiet"]
    assert [r for r in caplog.records if "b-good-quiet" in r.getMessage()] == []

"""k71: an allow carries no message to the session; the result says so instead of dropping it silently."""
import re

import pytest

from test_tools import DOUBT, S_A, env, spool_request, track_record  # noqa: F401

ASKED = {"basis": "user_said", "user_words": "Ja, aber nur in tmp/"}


def answer(env, decision, **extra):
    track_record(env, "box1", S_A.id)
    env.events[:] = [dict(DOUBT)]
    out = env.call("claude_inbox", action="answer", id="ev-1", decision=decision, **ASKED, **extra)
    assert out["status"] == "ok", out
    return out


def test_allow_with_a_message_says_the_message_did_not_reach_the_session(env):
    note = str(answer(env, "allow", message="aber nur in tmp/").get("note") or "")
    assert re.search(r"message|Nachricht|Text", note) and re.search(r"\b(no|not|nicht|kein\w*)\b", note), \
        "the result does not say that the message was not delivered: %r" % note
    assert re.search(r"send", note), "no way on named (claude_sessions send): %r" % note


@pytest.mark.parametrize("decision, extra", [("allow", {}), ("deny", {"message": "nein"})])
def test_no_note_where_nothing_is_lost(env, decision, extra):
    assert "note" not in answer(env, decision, **extra)

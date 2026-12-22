"""k154: `stop` that names no session follows the rule of `send` (k75).

The only session in the folder may be a later one that Hermes started for another conversation; it is
stopped only when `session` names it. No Claude session, no ssh: the tools run over test_tools' fakes.
"""
import re

import pytest

from test_page_actions import PageLikeHermes
from test_tools import KEY, OTHER_CONVERSATION, S_A, UUID_A, env, started_for  # noqa: F401

PLACES = pytest.mark.parametrize("place", [{"entry": "alpha"}, {"host": "box1", "path": "/srv/dev/alpha"}],
                                 ids=["entry", "host_path"])


def stops(env):
    return [(a[0].host, a[1]) for a, _k in env.calls("sessions.stop")]


@PLACES
@pytest.mark.parametrize("confirm", [{}, {"confirm": True}], ids=["plain", "confirm_true"])
def test_stop_without_session_stops_nothing_of_another_conversation(env, place, confirm):
    started_for(env, OTHER_CONVERSATION)

    out = env.call("claude_sessions", action="stop", **place, **confirm)

    assert stops(env) == [], "stopped another conversation's session: %s" % out
    assert env.calls("sessions.remove") == [] and env.calls("watcher.discard") == []
    assert out["status"] == "ambiguous", out
    assert [(s["id"], s["name"]) for s in out["sessions"]] == [(S_A.id, S_A.name)], out
    text = out["error"]
    assert re.search(r"\bsession\b", text) and re.search(r"(?i)only when the user", text), \
        "the text does not say when to pass session: %r" % text


@PLACES
@pytest.mark.parametrize("session", [S_A.id, S_A.name, UUID_A], ids=["id", "name", "uuid"])
def test_stop_that_names_another_conversations_session_stops_it(env, place, session):
    """Guard."""
    started_for(env, OTHER_CONVERSATION)
    out = env.call("claude_sessions", action="stop", session=session, **place)
    assert out["status"] == "ok", out
    assert stops(env) == [("box1", S_A.id)]


@PLACES
@pytest.mark.parametrize("origin", [KEY, ""], ids=["same_conversation", "no_stored_origin"])
def test_stop_without_session_still_stops_its_own(env, place, origin):
    """Guard."""
    started_for(env, origin)
    out = env.call("claude_sessions", action="stop", **place)
    assert out["status"] == "ok", out
    assert stops(env) == [("box1", S_A.id)]


@PLACES
def test_a_followed_session_still_asks_by_place(env, place):
    """Guard."""
    started_for(env, OTHER_CONVERSATION, followed=True)
    out = env.call("claude_sessions", action="stop", **place)
    assert out["status"] == "confirm_needed" and out["id"] == S_A.id, out
    assert stops(env) == []


@PLACES
def test_a_foreign_session_still_asks_by_place(env, place):
    """Guard."""
    env.sessions["box1"] = [S_A]
    out = env.call("claude_sessions", action="stop", **place)
    assert out["status"] == "confirm_needed" and out["id"] == S_A.id, out
    assert stops(env) == []


@PLACES
def test_remove_by_place_still_asks_and_names_the_session(env, place):
    """Guard."""
    started_for(env, OTHER_CONVERSATION)
    out = env.call("claude_sessions", action="remove", **place)
    assert out["status"] == "confirm_needed", out
    assert (out["id"], out["name"]) == (S_A.id, S_A.name)
    assert env.calls("sessions.remove") == []


def test_the_page_stop_is_unchanged(env):
    """Guard: the page names the session."""
    started_for(env, OTHER_CONVERSATION)
    deps = env.tools.Deps(hermes=PageLikeHermes(env.hermes.state), registry_path=env.path, remote=env.deps.remote)
    out = env.tools.page_stop(deps, "box1", S_A.id)
    assert out["status"] == "ok", out
    assert stops(env) == [("box1", S_A.id)]

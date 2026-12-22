"""k70 (1): a confirming `start` with another `mcp` than the previewed call starts nothing."""
import pytest

from claude_code_sessions import confirm_gate
from test_tools import env  # noqa: F401

ALPHA = "/srv/dev/alpha"


def preview(env, **extra):
    env.pending[ALPHA] = ["srv"]
    out = env.call("claude_sessions", action="start", entry="alpha", prompt="los", **extra)
    assert out["status"] == "confirm_needed", out
    return out


@pytest.mark.parametrize("first, then", [({"mcp": "disable"}, {}), ({}, {"mcp": "disable"})])
def test_another_mcp_on_the_confirming_call_starts_nothing(env, first, then):
    """The k50 gate keys the preview on all arguments, `mcp` included: servers the user was told stay off
    are never enabled by a confirming call that drops `mcp: "disable"`."""
    preview(env, **first)
    args = {"action": "start", "entry": "alpha", "prompt": "los", "confirm": True, "mcp_servers": ["srv"], **then}
    verdict = confirm_gate.pre_tool_call(tool_name="claude_sessions", args=dict(args), session_id=env.session_id,
                                         tool_call_id="c2")
    assert verdict["action"] == "block", verdict
    out = env.call_ungated("claude_sessions", **args)   # also a dispatcher that ran it anyway
    assert out["status"] == "confirm_needed", out
    assert env.calls("sessions.start") == []
    assert env.calls("claude_config.record_mcp_choice") == []
    # Control: the block is about `mcp`; the previewed arguments themselves reach the user's dialog.
    same = {**args, **first}
    if "mcp" not in first:
        del same["mcp"]
    verdict = confirm_gate.pre_tool_call(tool_name="claude_sessions", args=same, session_id=env.session_id,
                                         tool_call_id="c3")
    assert verdict["action"] == "approve", verdict

"""k120: a local session's plugin command arrives with platform "local" (gateway/session_commands.py ->
_hm_run_plugin_handler, platform=source.platform.value) and is shown as plain output."""
from test_command import ask, setup, world  # noqa: F401


def test_platform_local_gets_plain_lines_no_fence(setup):
    text = ask(setup, platform="local")
    assert "```" not in text, text
    assert text == ask(setup, platform="cli")

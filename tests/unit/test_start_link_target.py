"""k150: a folder reached through a link: whatever the yes is asked for (trust, bypassPermissions,
waiting MCP servers), the question names the real folder, and a yes given for one real folder never
starts a session in another.

All of claude_config is real on the fake host. Asserted are paths, status, calls and files, never the
wording of the description."""
import re
import shutil

import pytest

from fakes import posix_only
from test_claude_config import PARENT_MCP_LIST, PARENT_NAMES, host, mcp_json  # noqa: F401
from test_start_mcp_choice import linked, projects, repoint, start, trust, without  # noqa: F401
from test_tools import env  # noqa: F401

REASONS = ["bypass", "mcp", "untrusted"]


@pytest.fixture
def situation(env, host, linked, tmp_path):  # noqa: F811
    """`make(reason)`: `shortcut` -> dev/target, set up so that a start there asks for `reason` alone.
    dev/other is where the link can be moved to: trusted, and with the same waiting servers for "mcp"."""
    config_file, link, target = linked
    other = host / "dev" / "other"
    other.mkdir()

    def make(reason):
        if reason == "mcp":
            (tmp_path / "mcp-list.txt").write_text(PARENT_MCP_LIST, encoding="utf-8")
            mcp_json(target)
            mcp_json(other)
        else:
            (tmp_path / "mcp-list.txt").write_text("", encoding="utf-8")
        if reason == "untrusted":
            trust(config_file, other)
        else:
            trust(config_file, target, other)
        extra = {"permission_mode": "bypassPermissions"} if reason == "bypass" else {}
        servers = list(PARENT_NAMES) if reason == "mcp" else []
        return config_file, link, target, other, extra, servers

    return make


def ask(env, folder, reason, extra, servers):
    out = start(env, folder, **extra)
    assert out["status"] == "confirm_needed", out
    assert out["trust"] is (reason == "untrusted") and out["mcp_servers"] == servers, out
    return out


def yes(folder, extra, servers):
    return {"action": "start", "host": "box1", "path": str(folder), "prompt": "los", **extra,
            "confirm": True, "mcp_servers": servers}


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("reason", REASONS)
def test_the_question_names_the_link_and_the_real_folder(env, situation, reason):  # noqa: F811
    _config_file, link, target, _other, extra, servers = situation(reason)

    text = ask(env, link, reason, extra, servers)["description"]

    assert str(link) in text, text
    assert str(target) in text, "the folder the session really runs in is not named: %s" % text


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("reason", REASONS)
def test_a_link_that_did_not_move_starts_after_the_yes(env, situation, reason):  # noqa: F811
    config_file, link, target, _other, extra, servers = situation(reason)
    ask(env, link, reason, extra, servers)
    env.pass_the_gate("claude_sessions", yes(link, extra, servers))

    out = env.call_ungated("claude_sessions", **yes(link, extra, servers))

    assert out["status"] == "ok", out
    assert len(env.calls("sessions.start")) == 1, env.names()
    assert str(target) in projects(config_file)
    assert (target / ".claude" / "settings.local.json").exists() is (reason == "mcp")


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("reason", REASONS)
@pytest.mark.parametrize("swap", ["repointed", "link_to_plain", "plain_to_link"])
def test_a_folder_changed_before_the_yes_is_asked_about_again(env, situation, swap, reason):  # noqa: F811
    """Between question and yes the link moves, becomes a plain folder, or a plain folder becomes a link:
    the first yes does nothing and asks again, the second starts in the folder as it is now."""
    config_file, link, target, other, extra, servers = situation(reason)

    def make_plain():
        link.unlink()
        link.mkdir()
        if reason == "mcp":
            mcp_json(link)

    if swap == "plain_to_link":
        make_plain()
    if reason != "untrusted":
        trust(config_file, target, other, link)
    elif swap == "link_to_plain":
        trust(config_file, other, link)
    ask(env, link, reason, extra, servers)
    if swap == "repointed":
        repoint(link, other)
    elif swap == "link_to_plain":
        make_plain()
    else:
        shutil.rmtree(link)
        link.symlink_to(other)
    new, old = (link, target) if swap == "link_to_plain" else (other, link if swap == "plain_to_link" else target)
    before = config_file.read_bytes()
    args = yes(link, extra, servers)
    env.pass_the_gate("claude_sessions", args)

    out = env.call_ungated("claude_sessions", **args)

    assert env.calls("sessions.start") == [], "started in a folder the user was not asked about: %s" % out
    assert env.log == [], env.names()
    assert config_file.read_bytes() == before, "trust written for a folder nobody was asked about"
    for folder in (target, other, link):
        assert not (folder / ".claude").exists(), "an MCP choice was written in %s" % folder
    assert out["status"] == "confirm_needed", out
    assert str(new) in out["description"], "asks again without naming the new folder: %s" % out
    if swap != "plain_to_link":  # there the old folder is the path that is still named
        assert str(old) not in out["description"], "still names the old folder: %s" % out

    assert env.pass_the_gate("claude_sessions", args)["message"] == out["description"]
    again = env.call_ungated("claude_sessions", **args)

    assert again["status"] == "ok", again
    assert len(env.calls("sessions.start")) == 1, env.names()
    assert (new / ".claude" / "settings.local.json").exists() is (reason == "mcp")
    if swap != "plain_to_link":
        assert not (old / ".claude").exists(), "written in the old folder"


@posix_only("a symbolic link needs a privilege on Windows")
def test_a_trusted_link_without_anything_to_ask_starts_without_a_question(env, linked):  # noqa: F811
    config_file, link, target = linked
    trust(config_file, target)

    out = start(env, link)

    assert out["status"] == "ok", out
    assert len(env.calls("sessions.start")) == 1, env.names()


@pytest.mark.parametrize("reason", REASONS)
def test_a_folder_that_is_no_link_gets_no_second_path(env, host, situation, reason):  # noqa: F811
    _config_file, _link, target, _other, extra, servers = situation(reason)

    text = ask(env, target, reason, extra, servers)["description"]

    rest = without(text, target)
    assert str(target) in text, text
    assert str(host) not in rest, "a second path is named: %s" % text
    assert not re.search(r"(?i)link", rest), "a link is mentioned: %s" % text

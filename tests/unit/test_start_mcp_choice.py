"""k70 (1): a confirming `start` with another `mcp` than the previewed call starts nothing.
k148: `start` asks for and records the servers of a parent folder's .mcp.json."""
import json
import re
from pathlib import Path

import pytest

from fakes import bash_path, posix_pwd, posix_only
from claude_code_sessions import claude_config, confirm_gate
from test_claude_config import PARENT_MCP_LIST, PARENT_NAMES, host, make_remote, mcp_json  # noqa: F401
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


# --- k148: the servers of a parent's .mcp.json, with the real claude_config on the fake host ----

# The real functions, taken before `env` replaces them.
_REAL = {name: getattr(claude_config, name) for name in ("pending_mcp_servers", "record_mcp_choice")}
_REAL_TRUST = {name: getattr(claude_config, name) for name in ("is_trusted", "check_trust", "trust_folder")
               if hasattr(claude_config, name)}
_REAL_RUN = claude_config.run


@pytest.fixture
def monorepo(env, host, tmp_path, monkeypatch):
    """`env` with the MCP side real: a child folder without .mcp.json below one that has it."""
    for name, function in _REAL.items():
        monkeypatch.setattr(claude_config, name, function)
    monkeypatch.setattr(claude_config, "run",
                        lambda remote, argv, **kw: _REAL_RUN(make_remote(), argv, **kw))
    posix_pwd(monkeypatch)
    env.host_home = bash_path(host)
    parent = host / "dev" / "mono"
    mcp_json(parent)
    (parent / "app").mkdir()
    (tmp_path / "mcp-list.txt").write_text(PARENT_MCP_LIST, encoding="utf-8")
    return parent, parent / "app"


def start(env, child, **extra):
    return env.call("claude_sessions", action="start", host="box1", path=bash_path(child), prompt="los", **extra)


def test_start_asks_for_the_servers_of_a_parent_folder(env, monorepo):
    _parent, child = monorepo

    out = start(env, child)

    assert out["status"] == "confirm_needed", out
    assert out["mcp_servers"] == PARENT_NAMES and out["path"] == bash_path(child)
    for name in PARENT_NAMES:
        assert name in out["description"], out
    assert env.log == [], env.names()
    assert not (child / ".claude").exists(), "written before the yes"


@pytest.mark.parametrize("choice, key", [("disable", "disabledMcpjsonServers"),
                                         ("enable", "enabledMcpjsonServers")])
def test_start_records_the_choice_about_a_parents_servers_in_the_childs_settings(env, monorepo, choice, key):
    parent, child = monorepo

    out = start(env, child, confirm=True, mcp=choice, mcp_servers=list(PARENT_NAMES))

    assert out["status"] == "ok", out
    settings = child / ".claude" / "settings.local.json"
    assert settings.exists(), "the choice was not recorded in the folder of the session"
    assert json.loads(settings.read_text(encoding="utf-8")) == {key: PARENT_NAMES}
    assert not (parent / ".claude").exists(), "the parent folder was written"
    assert len(env.calls("sessions.start")) == 1, env.names()


# --- k149: a repository below a trusted folder asks for trust, with the real claude_config ------


@pytest.fixture
def clone(env, host, monkeypatch):
    """A git repository below a trusted folder on the fake host; all of claude_config real."""
    for name, function in {**_REAL, **_REAL_TRUST}.items():
        monkeypatch.setattr(claude_config, name, function)
    monkeypatch.setattr(claude_config, "run",
                        lambda remote, argv, **kw: _REAL_RUN(make_remote(), argv, **kw))
    posix_pwd(monkeypatch)
    env.host_home = bash_path(host)
    repo = host / "dev" / "clone"
    (repo / ".git").mkdir(parents=True)
    config = {"projects": {bash_path(host / "dev"): {"hasTrustDialogAccepted": True}}}
    (host / ".claude.json").write_text(json.dumps(config), encoding="utf-8")
    return host / ".claude.json", config, repo


def test_start_in_a_repository_below_a_trusted_folder_asks_and_then_trusts_exactly_it(env, clone):
    config_file, config, repo = clone

    out = start(env, repo)

    assert out["status"] == "confirm_needed", out
    assert out["trust"] is True and out["path"] == bash_path(repo) and out["mcp_servers"] == [], out
    assert env.log == [], env.names()
    assert json.loads(config_file.read_text(encoding="utf-8")) == config, "written before the yes"

    out = start(env, repo, confirm=True, mcp_servers=[])

    assert out["status"] == "ok", out
    expected = {"projects": {**config["projects"], bash_path(repo): {"hasTrustDialogAccepted": True}}}
    assert json.loads(config_file.read_text(encoding="utf-8")) == expected
    assert len(env.calls("sessions.start")) == 1, env.names()


# --- k149: a folder reached through a symbolic link ----------------------------------------------

LINK_WORDS = r"(?i)link"


@pytest.fixture
def linked(env, host, monkeypatch):
    """All of claude_config real on the fake host; `shortcut` -> dev/target, nothing trusted."""
    for name, function in {**_REAL, **_REAL_TRUST}.items():
        monkeypatch.setattr(claude_config, name, function)
    monkeypatch.setattr(claude_config, "run",
                        lambda remote, argv, **kw: _REAL_RUN(make_remote(), argv, **kw))
    posix_pwd(monkeypatch)
    env.host_home = bash_path(host)
    target = host / "dev" / "target"
    target.mkdir(parents=True)
    link = host / "shortcut"
    link.symlink_to(target)
    config_file = host / ".claude.json"
    config_file.write_text(json.dumps({"projects": {}}), encoding="utf-8")
    return config_file, link, target


def projects(config_file):
    return json.loads(config_file.read_text(encoding="utf-8"))["projects"]


def trust(config_file, *folders):
    config = {"projects": {bash_path(f): {"hasTrustDialogAccepted": True} for f in folders}}
    config_file.write_text(json.dumps(config), encoding="utf-8")


def repoint(link, target):
    link.unlink()
    link.symlink_to(target)


def yes_args(path):
    return {"action": "start", "host": "box1", "path": str(path), "prompt": "los", "confirm": True,
            "mcp_servers": []}


def without(text, *paths):
    """The description without the paths, whose names could themselves hold a searched word."""
    for path in sorted(map(str, paths), key=len, reverse=True):
        text = text.replace(path, "<folder>")
    return text


@posix_only("a symbolic link needs a privilege on Windows")
def test_start_through_a_link_names_the_real_folder_it_will_trust(env, linked):
    config_file, link, target = linked

    out = start(env, link)

    assert out["status"] == "confirm_needed" and out["trust"] is True, out
    text = out["description"]
    assert str(target) in text, "the folder that gets trusted is not named: %s" % text
    assert str(link) in text, "the named folder is not mentioned: %s" % text
    assert re.search(LINK_WORDS, without(text, link, target)), "not said that it is a link: %s" % text

    out = env.call("claude_sessions", **yes_args(link))

    assert out["status"] == "ok", out
    assert list(projects(config_file)) == [str(target)]
    assert len(env.calls("sessions.start")) == 1, env.names()


@pytest.mark.parametrize("spelled", ["{}", "{}/", "{}/./"], ids=["plain", "slash", "dot"])
def test_start_without_a_link_says_nothing_about_one(env, linked, spelled):
    _config_file, _link, target = linked

    out = start(env, spelled.format(bash_path(target)))

    assert out["status"] == "confirm_needed" and out["trust"] is True, out
    assert not re.search(LINK_WORDS, without(out["description"], bash_path(target))), out["description"]


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("new", ["untrusted", "home"])
def test_start_after_the_link_was_pointed_elsewhere_trusts_and_starts_nothing(env, host, linked, new):
    config_file, link, _target = linked
    other = host if new == "home" else host / "dev" / "other"
    other.mkdir(exist_ok=True)
    before = config_file.read_bytes()
    assert start(env, link)["status"] == "confirm_needed"
    repoint(link, other)
    env.pass_the_gate("claude_sessions", yes_args(link))

    out = env.call_ungated("claude_sessions", **yes_args(link))

    assert out["status"] in ("confirm_needed", "error", "rejected"), out
    assert env.calls("sessions.start") == [], env.names()
    assert config_file.read_bytes() == before, "trust written for a folder nobody was asked about"
    said = out.get("description") or out.get("error") or ""
    if new == "untrusted":
        assert str(other) in said or re.search(r"(?i)points to another folder", said), out
    if new == "untrusted" and out["status"] == "confirm_needed":
        assert str(other) in said, "asks again without naming the folder it would trust: %s" % said


@posix_only("a symbolic link needs a privilege on Windows")
def test_start_after_the_link_was_pointed_at_a_trusted_folder_writes_no_trust(env, host, linked):
    """A start in an already trusted folder needs no yes, so only the trust file is claimed here."""
    config_file, link, _target = linked
    other = host / "dev" / "other"
    other.mkdir()
    trust(config_file, other)
    before = config_file.read_bytes()
    assert start(env, link)["status"] == "confirm_needed"
    repoint(link, other)
    env.pass_the_gate("claude_sessions", yes_args(link))

    env.call_ungated("claude_sessions", **yes_args(link))

    assert config_file.read_bytes() == before, "trust written for a folder nobody was asked about"


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("after", range(1, 9))
def test_start_never_trusts_a_folder_the_dialog_did_not_name(env, host, linked, monkeypatch, after):
    """The link is pointed elsewhere while the confirmed call runs, after its `after`-th host call."""
    config_file, link, target = linked
    other = host / "dev" / "other"
    other.mkdir()
    assert start(env, link)["status"] == "confirm_needed"
    env.pass_the_gate("claude_sessions", yes_args(link))
    calls = []
    run = claude_config.run

    def retargeting(remote, argv, **kw):
        done = run(remote, argv, **kw)
        calls.append(argv)
        if len(calls) == after:
            repoint(link, other)
        return done

    monkeypatch.setattr(claude_config, "run", retargeting)

    env.call_ungated("claude_sessions", **yes_args(link))

    assert set(projects(config_file)) <= {str(target)}, projects(config_file)


@posix_only("a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("trusted", [False, True], ids=["untrusted", "trusted"])
@pytest.mark.parametrize("target", ["home", "above_home", "filesystem_root"])
def test_start_through_a_link_to_home_or_above_is_rejected_before_any_question(env, host, tmp_path, linked,
                                                                              target, trusted):
    config_file, link, _ = linked
    real = {"home": host, "above_home": tmp_path, "filesystem_root": Path("/")}[target]
    repoint(link, real)
    if trusted:
        trust(config_file, real)
    before = config_file.read_bytes()

    out = start(env, link)

    assert out["status"] == "rejected", out
    assert env.log == [], env.names()
    assert config_file.read_bytes() == before


# --- k149: control characters in a folder path ---------------------------------------------------


@posix_only("Windows allows no control character in a name")
@pytest.mark.parametrize("trusted", [False, True], ids=["untrusted", "trusted"])
@pytest.mark.parametrize("name", ["a\nb", "proj\n", "a\rb", "a\tb", "a\x1b[2Jb", "a\x7fb"],
                         ids=["newline", "trailing_newline", "return", "tab", "escape", "delete"])
@pytest.mark.parametrize("where", ["named", "real"])
def test_start_refuses_a_control_character_in_the_path(env, host, linked, where, name, trusted):
    config_file, link, _ = linked
    folder = host / "dev" / name
    folder.mkdir()
    (host / "dev" / "proj").mkdir(exist_ok=True)
    repoint(link, folder)
    if trusted:
        trust(config_file, host / "dev")
    before = config_file.read_bytes()

    out = start(env, folder if where == "named" else link)

    assert out["status"] in ("rejected", "error"), out
    assert env.log == [], env.names()
    assert config_file.read_bytes() == before
    assert not (folder / ".claude").exists() and not (host / "dev" / "proj" / ".claude").exists()

"""Card k137: `claude_sessions status`, and `check_in` on `start` and `follow`, through the tool handler on the
k138 stand-in machine."""
import json
import time
import types

import pytest

from claude_code_sessions import claude_config, here, permissions, sessions, tools, watcher
from claude_code_sessions.registry import Entry
from claude_code_sessions.remote import Remote

from fakes import posix_only
from k137_lines import call, dump, result
from k138_world import UUID, agent, watching, world  # noqa: F401

pytestmark = posix_only("the stand-in machine is a posix one")

H, S, F, DONE = "localhost", "11111111", "22222222", "33333333"


@pytest.fixture(autouse=True)
def over_ssh(world, monkeypatch):
    """No proof for a read without ssh (k138): every read goes through the fake ssh, where it is counted."""
    monkeypatch.setattr(here, "_spawn", lambda fn: None)


@pytest.fixture
def env(world, monkeypatch):
    hosts = world.tmp / "hosts.yaml"
    hosts.write_text("hosts:\n  localhost: {commands: [claude]}\n  down: {commands: [claude]}\n"
                     "  slow: {commands: [claude]}\nentries:\n  a: {host: localhost, path: /x, description: d}\n"
                     "  b: {host: localhost, path: /y, description: d}\n")
    hermes, _ = watching(world)                # Hermes started S
    monkeypatch.setattr(watcher, "ensure", lambda *a: None)
    slow = world.tmp / "slow"
    slow.write_text("#!/bin/sh\nexec sleep 4\n")
    slow.chmod(0o755)
    remotes = {"localhost": world.remote(), "down": Remote("down", ssh=("false",)),
               "slow": Remote("slow", ssh=(str(slow),))}
    deps = types.SimpleNamespace(hermes=hermes, registry_path=hosts, remote=remotes.__getitem__)
    world.agents(agent(), agent(F, cwd="/y", name="other", state="blocked", waitingFor="dialog open"),
                 agent(DONE, state="done", status=None))
    folder = world.home / ".claude/projects/-x"
    folder.mkdir(parents=True)
    (folder / (UUID + ".jsonl")).write_text("".join(
        dump(line) + "\n" for line in [result("q", 90, error=True), call("t", "Bash", {"command": "make"}, 60)]))

    def ask(action="status", **args):
        return json.loads(tools.claude_sessions({"action": action, **args}, deps))

    return types.SimpleNamespace(ask=ask, world=world, hermes=hermes, records=lambda: watcher._tracked(hermes.state, H))


def test_without_arguments_the_tracked_sessions_stand_in_one_row_each(env):
    before = json.dumps(env.hermes.state.d, sort_keys=True)
    out = env.ask()
    assert out["status"] == "ok" and "unreachable" not in out, out
    [row] = out["sessions"]
    assert list(row) == ["host", "id", "name", "entry", "tracking", "state", "status", "waiting_for", "phase",
                         "last_line_s", "last_tool", "tools_running", "errors", "check_in"]
    assert 59 <= row.pop("last_line_s") <= 90
    assert row == {"host": H, "id": S, "name": "n", "entry": "a", "tracking": "own", "state": "working",
                   "status": "busy", "waiting_for": None, "phase": "tool",
                   "last_tool": {"name": "Bash", "summary": "make", "running": True}, "tools_running": 1,
                   "errors": 1, "check_in": None}
    assert json.dumps(env.hermes.state.d, sort_keys=True) == before      # read only
    assert len(env.world.ssh_calls()) == 2                               # the listing and the transcripts
    env.ask()
    assert len(env.world.ssh_calls()) == 3                               # the listing is reused


def test_with_nothing_tracked_no_host_is_asked(env):
    env.hermes.state.d.clear()
    out = env.ask()
    assert out["status"] == "ok" and out["sessions"] == [] and "claude_sessions list" in out["note"]
    assert env.world.ssh_calls() == []


def test_host_entry_and_session_choose(env):
    def ids(**args):
        return [row["id"] for row in env.ask(**args)["sessions"]]

    assert ids(host=H) == [S, F, DONE]
    assert ids(entry="b") == [F]
    assert ids(host=H, session="other") == [F]
    assert ids(session=UUID) == [S]


def test_a_session_without_a_transcript_is_listed_and_says_why(env):
    [row] = env.ask(host=H, session=F)["sessions"]
    assert (row["tracking"], row["phase"], row["errors"], row["last_tool"], row["waiting_for"]) == (
        "foreign", None, None, None, "dialog open")
    assert row["error"]


def test_a_read_of_the_transcripts_that_fails_leaves_the_listing(env):
    env.world.write_ssh(before='case $c in *subagents*) echo broken >&2; exit 7;; esac')
    out = env.ask(host=H)
    assert [row["id"] for row in out["sessions"]] == [S, F, DONE]
    assert all(row["phase"] is None and "broken" in row["error"] for row in out["sessions"]), out


@pytest.mark.parametrize("args, status", [({"host": H, "session": "nope"}, "not_found"), ({"host": "zz"}, "not_found"),
                                          ({"entry": "zz"}, "not_found"), ({"host": H, "path": "/x"}, "rejected")])
def test_what_cannot_be_asked_for_is_said(env, args, status):
    assert env.ask(**args)["status"] == status


def test_a_host_that_does_not_answer_is_named_and_holds_nobody_up(env, monkeypatch):
    monkeypatch.setattr(tools, "STATUS_DEADLINE_S", 2)
    for name in ("down", "slow"):
        watcher.track(env.hermes.state, name, S, entry=Entry(name="z", host=name, path="/x", description="d"),
                      task="t", origin="o")
    began = time.monotonic()
    out = env.ask()
    assert time.monotonic() - began < 3.5
    assert [row["host"] for row in out["sessions"]] == [H]
    assert {u["host"] for u in out["unreachable"]} == {"down", "slow"} and all(u["error"] for u in out["unreachable"])
    out = env.ask(session="nope")
    assert out["status"] == "not_found" and {u["host"] for u in out["unreachable"]} == {"down", "slow"}, out


BAD = [{"check_in": 4}, {"check_in": 721}, {"check_in": True}, {"check_in": "10"}, {"check_in": 5.5},
       {"check_in": 10, "check_in_repeat": "yes"}, {"check_in_repeat": True},
       {"check_in": 0, "check_in_repeat": True}]


@pytest.mark.parametrize("args", BAD + [{"check_in": 0}], ids=json.dumps)
def test_a_bad_check_in_is_refused_before_a_start_does_anything(env, args):
    assert env.ask("start", entry="a", prompt="x", **args)["status"] == "rejected"
    assert env.world.ssh_calls() == []


@pytest.mark.parametrize("args", BAD, ids=json.dumps)
def test_a_bad_check_in_is_refused_by_follow(env, args):
    assert env.ask("follow", host=H, session=S, **args)["status"] == "rejected"
    assert env.world.ssh_calls() == []


def test_follow_with_check_in_leaves_an_own_session_own(env):
    out = env.ask("follow", host=H, session=S, check_in=30)
    assert (out["status"], out["tracking"]) == ("ok", "own"), out
    assert set(out["check_in"]) == {"next"} and "30 min" in out["note"]
    record = env.records()[S]
    assert not record.get("followed") and record["task"] == "t"
    assert record["check_in"]["origin"] == env.hermes.current_session_key()


def test_follow_with_check_in_and_then_zero(env):
    out = env.ask("follow", host=H, session=F, check_in=30, check_in_repeat=True)
    assert out["tracking"] == "followed" and out["check_in"]["every_min"] == 30 and "until" in out["check_in"]
    assert env.ask(host=H, session=F)["sessions"][0]["check_in"] == out["check_in"]
    out = env.ask("follow", host=H, session=F, check_in=0)
    assert out["tracking"] == "followed" and "check_in" not in env.records()[F]      # still followed


def test_zero_only_cancels_and_follows_nothing(env):
    out = env.ask("follow", host=H, session=DONE, check_in=0)
    assert (out["status"], out["tracking"]) == ("ok", "foreign") and DONE not in env.records()


def test_a_finished_session_takes_no_check_in(env):
    assert env.ask("follow", host=H, session=DONE, check_in=5)["status"] == "rejected"
    env.world.agents(agent(state="done"))
    assert env.ask("follow", host=H, session=S, check_in=5)["status"] == "rejected"      # an own one too
    assert "check_in" not in env.records()[S]


def test_start_with_check_in(env, monkeypatch):
    (env.world.home / "w").mkdir()
    monkeypatch.setattr(claude_config, "check_trust", lambda remote, folder: (True, folder))
    monkeypatch.setattr(claude_config, "pending_mcp_servers", lambda remote, folder: [])
    monkeypatch.setattr(permissions, "install", lambda remote: "/h")
    monkeypatch.setattr(sessions, "start", lambda *a, **k: "44444444")     # no real session is started
    out = env.ask("start", host=H, path="/w", prompt="p", check_in=45, check_in_repeat=True)
    assert out["status"] == "ok" and out["check_in"]["every_min"] == 45, out
    assert env.records()["44444444"]["check_in"]["every"] == 2700
    out = env.ask("start", host=H, path="/w", prompt="p")
    assert out["status"] == "ok" and "check_in" not in out and "check_in" not in env.records()["44444444"]

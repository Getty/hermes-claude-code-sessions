"""Card k138: a watcher pass lists and reads the spool in one call; on a proven host it reads without ssh and
asks over ssh before anything counts as gone; the page reads transcript and open requests cheaply."""
import asyncio
import importlib
import importlib.util
import json
import logging
import types
from pathlib import Path

import pytest

from claude_code_sessions import here, overview, permissions, remote, sessions, tools, watcher
from claude_code_sessions.remote import RemoteError

from fakes import posix_only
from k138_world import SPOOL, UUID, Hermes, agent, clock, passes, watching, world  # noqa: F401

pytestmark = posix_only("the stand-in machine is a posix one")

PACKAGE = Path(__file__).resolve().parents[2] / "claude_code_sessions"


@pytest.fixture
def no_proof(monkeypatch):
    monkeypatch.setattr(here, "_spawn", lambda fn: None)


@pytest.fixture(autouse=True)
def _forget_the_home():
    tools._homes.pop("localhost", None)
    yield
    tools._homes.pop("localhost", None)


def both(**more):
    return remote.Together(sessions.LIST_ARGV, permissions.PENDING_ARGV, **more)


# --- one call for the listing and the spool --------------------------------------------------------

def test_a_pass_that_lists_and_reads_the_spool_is_one_call(world, no_proof):
    world.request()
    hermes, w = watching(world)
    passes(w, 3)
    calls = world.ssh_calls()
    assert len(calls) == 3, calls
    assert "claude agents --json" in calls[0] and "*.req" in calls[0]
    assert all("agents" not in c and "*.req" in c for c in calls[1:])
    assert [ev["request_id"] for ev in watcher.inbox(hermes.state)] == ["req1"]


def test_followed_sessions_only_cost_one_call_for_several_passes(world, no_proof):
    hermes, w = watching(world, followed=True)
    passes(w, 4)
    assert len(world.ssh_calls()) == 1


def test_a_failed_listing_does_not_cost_the_requests(world, no_proof, caplog):
    world.request()
    world.hook('[ "$1" = agents ] && { echo broken >&2; exit 255; }\n')
    hermes, w = watching(world)
    records = watcher._tracked(hermes.state, "localhost")
    records["11111111"]["session_id"] = UUID  # the UUID a listing would have given
    watcher._set_tracked(hermes.state, "localhost", records)
    passes(w, 1)
    assert "claude agents --json failed on localhost: broken" in caplog.text
    assert [ev["request_id"] for ev in watcher.inbox(hermes.state)] == ["req1"]


def test_a_failed_spool_read_does_not_cost_the_listing(world, no_proof, caplog, monkeypatch):
    monkeypatch.setattr(permissions, "PENDING_ARGV", ["sh", "-c", "echo nope >&2; exit 7"])
    hermes, w = watching(world)
    passes(w, 1)
    assert "reading the requests on localhost" in caplog.text and "exit 7" in caplog.text and "nope" in caplog.text
    assert "listing the sessions on localhost" not in caplog.text
    record = watcher._tracked(hermes.state, "localhost")["11111111"]
    assert record["session_id"] == UUID, "the listing of the same call was not used"


def test_each_command_keeps_its_own_code_output_and_errors(world):
    one, two = ["printf", "a\\0b"], ["sh", "-c", "echo x; echo why >&2; exit 255"]
    r = world.remote(together=remote.Together(one, two))
    first, second = remote.run(r, one), remote.run(r, two)
    assert (first.rc, first.out, first.err) == (0, "a\0b", "")
    assert (second.rc, second.out, second.err) == (255, "x\n", "why\n")
    assert len(world.ssh_calls()) == 1


def test_a_listing_that_hangs_does_not_cost_the_requests(world):
    world.hook('[ "$1" = agents ] && sleep 9\n')
    world.request()
    r = world.remote(together=both())
    with pytest.raises(RemoteError) as caught:
        remote.run(r, sessions.LIST_ARGV, timeout=1)
    assert caught.value.reason == "timeout"
    assert [q.id for q in permissions.pending(r)] == ["req1"]
    assert len(world.ssh_calls()) == 2


def test_an_unreachable_host_is_asked_once(world):
    world.write_ssh(before="exit 255")
    r = world.remote(together=both())
    for ask in (sessions.list_sessions, permissions.pending):
        with pytest.raises(RemoteError):
            ask(r)
    assert len(world.ssh_calls()) == 1


def test_an_answer_is_handed_out_once(world):
    r = world.remote(together=both())
    sessions.list_sessions(r)
    sessions.list_sessions(r)
    assert len(world.ssh_calls()) == 2


def test_an_answer_that_has_grown_old_is_asked_again(world):
    r = world.remote(together=both(fresh_s=5))
    sessions.list_sessions(r)
    r.together._at -= 6
    permissions.pending(r)
    assert len(world.ssh_calls()) == 2


def test_a_stop_after_the_shared_call_silences_the_doubt(world, no_proof, monkeypatch):
    """k146: the spool was read with the listing, so a stop seen since that call counts."""
    world.request()
    hermes, w = watching(world)
    real = sessions.list_sessions

    def listed(r):
        out = real(r)
        watcher.discard_doubts(hermes.state, "localhost", "11111111")
        return out
    monkeypatch.setattr(sessions, "list_sessions", listed)
    passes(w, 1)
    assert watcher.inbox(hermes.state) == []


# --- the watcher on the local path -----------------------------------------------------------------

def test_a_proven_watcher_starts_no_ssh_to_read_but_answers_over_it(world):
    world.proven()
    world.request()
    hermes, w = watching(world)
    hermes.ask_model = lambda prompt: "allow: fine"
    passes(w, 3)
    calls = world.ssh_calls()
    assert len(calls) == 1 and ".ans" in calls[0], calls
    assert (world.home / SPOOL / "spool/req1.ans").exists()


def test_a_proven_watcher_with_nothing_to_answer_starts_no_ssh(world):
    world.proven()
    hermes, w = watching(world, sessions_s=0)
    passes(w, 3)
    assert world.ssh_calls() == []


def only_ssh_sees_the_sessions(world):
    world.hook('[ -z "$SSH_CLIENT" ] && [ "$1" = agents ] && { echo "[]"; exit; }\n')


def test_a_session_only_ssh_lists_is_kept_and_ssh_is_used_from_then_on(world, clock, caplog):
    world.proven()
    hermes, w = watching(world, sessions_s=0)
    only_ssh_sees_the_sessions(world)
    passes(w, 2)
    assert "11111111" in watcher._tracked(hermes.state, "localhost"), "dropped on the word of the local list"
    assert "read over ssh from now on" in caplog.text
    clock[0] += 100000
    here.reading(world.remote())
    assert here.reading(world.remote()).local is None


def test_the_target_of_a_messenger_is_confirmed_over_ssh_too(world, monkeypatch):
    world.proven()
    hermes = Hermes(world)
    w = watcher.Watcher(hermes, world.remote(), poll_s=0, sessions_s=0)
    monkeypatch.setitem(watcher._messengers, (hermes, "localhost"), [{"target": "11111111"}])
    only_ssh_sees_the_sessions(world)
    asyncio.run(w._list())
    assert [i.id for i in w._listing] == ["11111111"]
    assert len(world.ssh_calls()) == 1 and here.reading(world.remote()).local is None


def test_a_session_that_is_gone_is_dropped_after_one_confirmation(world):
    world.proven()
    hermes, w = watching(world, sessions_s=0)
    world.agents()
    asyncio.run(w._list())
    assert watcher._tracked(hermes.state, "localhost") == {}
    assert len(world.ssh_calls()) == 1
    assert here.reading(world.remote()).local is not None, "both lists agree: the proof stands"


def test_without_a_confirmation_nothing_is_dropped(world):
    world.proven()
    hermes, w = watching(world, sessions_s=0)
    world.agents()
    world.write_ssh(before="exit 255")
    assert asyncio.run(w._list()) is False
    assert "11111111" in watcher._tracked(hermes.state, "localhost")


# --- the overview and the page ---------------------------------------------------------------------

def make_overview(world):
    hosts = world.tmp / "hosts.yaml"
    hosts.write_text("hosts:\n  localhost: {commands: [claude]}\nentries:\n"
                     "  a: {host: localhost, path: ~/dev, description: d}\n")
    hermes = Hermes(world)
    hermes.registry_path = hosts
    return overview.Overview(types.SimpleNamespace(hermes=hermes, registry_path=hosts,
                                                   remote=lambda alias: world.remote()))


def page_api(name):
    spec = importlib.util.spec_from_file_location(name, PACKAGE / "dashboard/plugin_api.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    api._package = lambda: importlib.import_module("claude_code_sessions")
    return api


def test_the_overview_asks_a_proven_host_without_ssh(world):
    world.proven()
    answer = make_overview(world).hosts(force=True)[0]
    assert answer.error is None and len(answer.sessions) == 1
    assert world.ssh_calls() == []


def test_the_transcript_of_a_proven_host_is_read_without_ssh(world, monkeypatch):
    api = page_api("k138_api_transcript")
    project = world.home / ".claude/projects/-x"
    project.mkdir(parents=True)
    line = {"type": "assistant", "message": {"content": [{"type": "text", "text": "grüß \U0001f600"}]}}
    (project / (UUID + ".jsonl")).write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
    listed = make_overview(world)
    listed.hosts(force=True)
    monkeypatch.setattr(api, "_overview", lambda: listed)
    world.proven()
    out = api._read_transcript("localhost", "11111111", None)
    assert "grüß \U0001f600" in json.dumps(out, ensure_ascii=False)
    assert world.ssh_calls() == []


def with_doubts(world):
    hermes, _ = watching(world)
    for n in range(5):
        watcher._add_event(hermes.state, "doubt", "localhost", "11111111", "t", request_id="r%d" % n,
                           tool_name="Bash")
    watcher._add_event(hermes.state, "doubt", "localhost", "99999999", "t", request_id="foreign", tool_name="Bash")
    return hermes, types.SimpleNamespace(deps=types.SimpleNamespace(hermes=hermes, registry_path="p"))


def test_one_tick_of_the_page_reads_each_key_of_the_state_once(world):
    api = page_api("k138_api_requests")
    hermes, found = with_doubts(world)
    hermes.state.read.clear()
    got = api._open_requests(found)
    assert [r["request_id"] for r in got] == ["r%d" % n for n in range(5)], "only sessions Hermes started"
    assert set(got[0]) == {"request_id", "host", "session", "tool_name"}
    assert len(hermes.state.read) == len(set(hermes.state.read)) == 2, hermes.state.read


def test_an_unreadable_state_is_said_once_until_it_works_again(world, caplog):
    api = page_api("k138_api_unreadable")
    hermes, found = with_doubts(world)
    good = hermes.state.get

    def bad(*args):
        raise RuntimeError("Cannot parse")

    caplog.set_level(logging.INFO)
    for _ in range(2):
        hermes.state.get = bad
        assert [api._open_requests(found) for _ in range(5)] == [None] * 5
        hermes.state.get = good
        assert len(api._open_requests(found)) == 5
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING]
    again = [r for r in caplog.records if "read again" in r.getMessage()]
    assert (len(warned), len(again)) == (2, 2), caplog.text

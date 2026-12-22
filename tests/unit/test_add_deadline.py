"""k44: `claude_hosts add` has one overall bound below Hermes' tool deadline.

The real tool, discovery, hook install and remote.run against `tests/fake_ssh`. A slow or large host is
played in virtual time at the seam `Remote.deadline` ends in: `remote` gets a fake clock (`tools` too)
and a `subprocess.run` that charges the commands holding a marker their seconds to that clock, and raises
TimeoutExpired when the timeout it was given is shorter. No test waits for real seconds, so the load of
the machine changes nothing. HOME is a throwaway directory, `claude` and `ack-doctor` there are
stand-ins. No real ssh, no real `claude`.

Decisions of the test writer (the worker takes these names):
- `tools.ADD_DEADLINE_S` is the bound over all ssh steps of `add`, the project scan included; the tool
  reads it at call time, so the tests shorten it.
- A scan cut by the bound: `status: ok`, the host saved, `scan_error` (and `hint`, if any) naming `scan`.
- A step before saving that runs out: `status: error`, nothing saved, `error` names the step.
"""
import json
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from claude_code_sessions import confirm_gate, registry, remote, tools
from claude_code_sessions.remote import Remote
from fakes import FAKE_SSH, profile_path_line, write_script

TOOL_DEADLINE_S = 420   # Hermes' tool deadline at the pin (docs/hermes-interfaces.md 6)
BOUND_S = 20            # the shortened bound of the tests, in virtual seconds
SLOW_S = 25             # a slow call: past the bound, below every call's own timeout (30 s and more)
REAL_TIMEOUT_S = 300    # what the real child gets instead: only against a hanging test


class Clock:
    """Virtual time: it moves only when a slow call charges it."""

    def __init__(self):
        self.start = self.now = 1000.0
        self.slow_on, self.delay = None, 0

    def monotonic(self):
        return self.now

    @property
    def elapsed(self):
        return self.now - self.start

    def run(self, cmd, *, timeout, **kw):
        """`subprocess.run` as `remote` calls it, the answer late by `delay` virtual seconds."""
        cost = self.delay if self.slow_on is not None and self.slow_on in " ".join(cmd) else 0
        if cost > timeout:
            self.now += timeout
            raise subprocess.TimeoutExpired(cmd, timeout)
        self.now += cost
        return subprocess.run(cmd, timeout=REAL_TIMEOUT_S, **kw)


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class Hermes:
    def __init__(self):
        self.state = Store()

    def current_session_key(self):
        return ""


@pytest.fixture
def add(tmp_path, monkeypatch, login_profile):
    """`add(slow_on, delay=...)`: run a confirmed `add` of box9; returns (result, clock, registry path).
    `add.scan(slow_on)` runs `scan` on the same registry."""
    home, bindir = tmp_path / "home", tmp_path / "bin"
    (home / "dev" / "alpha").mkdir(parents=True)
    (home / "dev" / "alpha" / "CLAUDE.md").write_text("# Alpha\n", encoding="utf-8")
    bindir.mkdir()
    for name in ("claude", "ack-doctor"):
        write_script(bindir / name, "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("HOME", str(home))
    login_profile(profile_path_line(bindir))
    path = tmp_path / "claude-code-sessions.yaml"
    deps = tools.Deps(hermes=Hermes(), registry_path=path,
                      remote=lambda alias: Remote(host=alias, ssh=(sys.executable, "-IS", str(FAKE_SSH))))
    clock = Clock()
    monkeypatch.setattr(tools, "time", SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(remote, "time", SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(remote, "subprocess", SimpleNamespace(**{**vars(subprocess), "run": clock.run}))
    monkeypatch.setattr(tools, "ADD_DEADLINE_S", BOUND_S, raising=False)

    def slow(slow_on, delay):
        clock.start = clock.now
        clock.slow_on, clock.delay = slow_on, delay

    def run(slow_on, delay=SLOW_S):
        slow(slow_on, delay)
        args = {"action": "add", "host": "box9", "confirm": True}
        preview = json.loads(tools.claude_hosts({"action": "add", "host": "box9"}, deps, session_id="s1"))
        assert preview["status"] == "confirm_needed", preview
        verdict = confirm_gate.pre_tool_call(tool_name="claude_hosts", args=dict(args), session_id="s1",
                                             tool_call_id="call_1")
        assert verdict and verdict["action"] == "approve", verdict
        out = json.loads(tools.claude_hosts(args, deps, session_id="s1"))
        return out, clock, path

    def scan(slow_on, delay=SLOW_S):
        slow(slow_on, delay)
        return json.loads(tools.claude_hosts({"action": "scan", "host": "box9"}, deps, session_id="s1")), clock

    run.scan = scan
    return run


def _saved(path):
    return "box9" in registry.load(path).hosts


def test_add_has_a_bound_clearly_below_hermes_tool_deadline():
    bound = getattr(tools, "ADD_DEADLINE_S", None)
    assert bound is not None, "tools.ADD_DEADLINE_S is missing"
    assert 0 < bound <= TOOL_DEADLINE_S - 60


def test_add_against_the_fake_host_works_when_nothing_is_slow(add):
    """Guard (green before the fix): the harness itself, so the red ones below fail on time only."""
    out, _clock, path = add(None)
    assert out["status"] == "ok" and _saved(path), out
    assert [s["name"] for s in out["suggestions"]] == ["alpha"] and "scan_error" not in out, out
    assert out["messenger_ok"] is True, out


def test_a_slow_project_scan_is_cut_and_the_host_is_saved(add):
    out, clock, path = add("CLAUDE.md")
    assert clock.elapsed == pytest.approx(BOUND_S), "not cut at the bound: %s s, %s" % (clock.elapsed, out)
    assert out["status"] == "ok" and _saved(path), out
    assert out["suggestions"] == [] and out.get("scan_error"), "the cut scan is not reported: %s" % out
    assert re.search(r"\bscan\b", out["scan_error"] + " " + out.get("hint", "")), \
        "no way on named (claude_hosts scan): %s" % out


def test_a_messenger_probe_cut_by_the_bound_saves_the_host_and_names_the_cause(add):
    out, clock, path = add("answer only OK")
    assert clock.elapsed == pytest.approx(BOUND_S), "not cut at the bound: %s s, %s" % (clock.elapsed, out)
    assert out["status"] == "ok" and _saved(path), out
    assert out["messenger_ok"] is False, out
    assert re.search(r"time limit of %s s for all steps" % BOUND_S, out.get("warning", "")), "the cause is not named: %s" % out


def test_scan_alone_that_runs_into_the_bound_is_an_error(add):
    first, _clock, _path = add(None)
    assert first["status"] == "ok", first
    out, clock = add.scan("CLAUDE.md")
    assert clock.elapsed == pytest.approx(BOUND_S), "not cut at the bound: %s s, %s" % (clock.elapsed, out)
    assert out["status"] == "error" and out.get("error"), out
    assert "suggestions" not in out, out


@pytest.mark.parametrize("slow_on, step", [
    ("uname -s", r"uname|detect|\bOS\b"),
    ("compgen", r"compgen|claude_with|command"),
    ("permission-hook.sh", r"[Hh]ook"),
], ids=["os_probe", "command_discovery", "hook_install"])
def test_a_step_before_saving_that_runs_out_is_an_error_naming_it(add, slow_on, step):
    out, clock, path = add(slow_on)
    assert clock.elapsed == pytest.approx(BOUND_S), "not cut at the bound: %s s, %s" % (clock.elapsed, out)
    assert out["status"] == "error", out
    assert not _saved(path), "a host is saved although its checks were not finished"
    assert re.search(step, out["error"]), "the step is not named: %s" % out["error"]


def test_the_bound_is_over_all_steps_together_not_per_step(add):
    """Every ssh call answers 7 s late, each inside the bound, all of them together not."""
    out, clock, path = add("", delay=7)
    assert clock.elapsed == pytest.approx(BOUND_S), "not cut at the bound: %s s, %s" % (clock.elapsed, out)
    assert out["status"] == "error" and not _saved(path), out

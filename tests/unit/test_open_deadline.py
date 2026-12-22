"""k140: `claude_sessions open` has one bound of 300 s over all hosts together, as `add` has (k44). Real tool,
discovery and remote.run against tests/fake_ssh; time is virtual (the seam of test_add_deadline)."""
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from claude_code_sessions import remote, tools
from claude_code_sessions.remote import Remote
from fakes import FAKE_SSH, profile_path_line
from test_add_deadline import Clock, Hermes

BOUND_S = 300
HOSTS = ["box1", "box2", "box3", "box4"]


class Slow(Clock):
    """Every ssh call answers `delay` virtual seconds late."""

    def run(self, cmd, *, timeout, **kw):
        if self.delay > timeout:
            self.now += timeout
            raise subprocess.TimeoutExpired(cmd, timeout)
        self.now += self.delay
        return subprocess.run(cmd, timeout=300, **kw)


@pytest.fixture
def opened(tmp_path, monkeypatch, login_profile):
    home = tmp_path / "home"
    (home / "dev" / "alpha").mkdir(parents=True)
    (home / "dev" / "alpha" / "CLAUDE.md").write_text("# Alpha\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    login_profile(profile_path_line(tmp_path))
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text("hosts:\n" + "".join(
        '  %s:\n    search_roots: ["~/dev"]\n    commands: [claude]\n' % h for h in HOSTS), encoding="utf-8")
    deps = tools.Deps(hermes=Hermes(), registry_path=path,
                      remote=lambda alias: Remote(host=alias, ssh=(sys.executable, "-IS", str(FAKE_SSH))))
    clock = Slow()
    monkeypatch.setattr(tools, "time", SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(remote, "time", SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(remote, "subprocess", SimpleNamespace(**{**vars(subprocess), "run": clock.run}))

    def run(delay):
        clock.delay = delay
        out = json.loads(tools.claude_sessions({"action": "open", "project": "alpha"}, deps, session_id="s1"))
        return out, clock.elapsed

    return run


def test_without_delay_all_hosts_answer(opened):
    """Guard (green today)."""
    out, _ = opened(0)
    assert out["status"] == "ambiguous" and [m["host"] for m in out["matches"]] == HOSTS, out


def test_the_bound_is_over_the_whole_call_and_cut_hosts_are_errors(opened):
    # 110 s each, below the scan's own 120 s: two hosts fit, the third is cut, the fourth has no time left
    out, elapsed = opened(110)
    assert elapsed <= BOUND_S + 0.01, "the call took %s virtual seconds: %s" % (elapsed, out)
    assert [m["host"] for m in out["matches"]] == ["box1", "box2"], out
    assert [e["host"] for e in out["errors"]] == ["box3", "box4"], out

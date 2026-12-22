"""k122: an unload stops the page polls of its own profile (registry path) only. Real poll threads, fake
list_sessions, one module copy."""
import threading
import time
from types import SimpleNamespace

import pytest

import plugin_copy

COPY = "hccs_unload_profile_copy"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    asked = {"a": 0, "b": 0}
    homes = {}
    for p in asked:
        homes[p] = tmp_path / p
        homes[p].mkdir()
        (homes[p] / "claude-code-sessions.yaml").write_text(
            plugin_copy.REGISTRY.replace("box1", "box-" + p), encoding="utf-8")
    ctxs, watched = [], []
    before = set(threading.enumerate())
    package = plugin_copy.load(COPY)

    def listed(remote):
        asked[remote.host[-1]] += 1
        return []

    monkeypatch.setattr(package.sessions, "list_sessions", listed)
    monkeypatch.setattr(package.overview, "TICK_S", 0.02)

    def load(profile):
        monkeypatch.setenv("HERMES_HOME", str(homes[profile]))
        ctx = plugin_copy.Ctx()
        package.hermes_host.HermesHost(ctx)
        ctxs.append(ctx)
        return ctx

    def watch(profile):
        """A page of `profile`, served by the one module copy."""
        deps = SimpleNamespace(hermes=SimpleNamespace(state=plugin_copy.Store()),
                               registry_path=homes[profile] / "claude-code-sessions.yaml",
                               remote=lambda alias: package.tools.Remote(host=alias))
        watched.append(package.overview.for_deps(deps))
        watched[-1].viewer_open()

    yield SimpleNamespace(load=load, watch=watch, asked=asked)
    for ctx in ctxs:
        ctx.unload()
    for found in watched:   # a page nobody unloaded keeps polling while it is watched
        found.viewer_close()
    for thread in set(threading.enumerate()) - before:
        if thread.name.startswith("claude_code_sessions-"):
            thread.join(10)
            assert not thread.is_alive(), "%s outlives the test" % thread.name
    package.overview.reset()
    plugin_copy.evict(COPY)


def grows(asked, p):
    before = asked[p]
    end = time.monotonic() + 10
    while time.monotonic() < end and asked[p] < before + 3:
        time.sleep(0.01)
    return asked[p] >= before + 3


def quiet(asked, p):
    return plugin_copy.settles(lambda: asked[p])


@pytest.mark.parametrize("b_loaded", [False, True], ids=["page_only", "also_loaded"])
def test_unloading_one_profile_leaves_the_other_profiles_poll(rig, b_loaded):
    a = rig.load("a")
    if b_loaded:
        rig.load("b")
    rig.watch("a")
    rig.watch("b")
    assert grows(rig.asked, "a") and grows(rig.asked, "b")
    a.unload()
    assert quiet(rig.asked, "a"), "the unloaded profile is still asked"
    assert grows(rig.asked, "b"), "the other profile's page poll stopped too"
    rig.watch("a")
    assert quiet(rig.asked, "a"), "a later page of the unloaded profile started its poll again"

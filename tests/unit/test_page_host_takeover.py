"""`PageHost` takes the old state over too (card k131 review finding, k129 follow-up).

The page backend (`dashboard/plugin_api.py`) has no `ctx`: its `PageHost` reads and writes the plugin's
state through `hermes_cli.plugins_state.PluginState(PLUGIN_ID)`. In a home that only has the old
`plugin-data/agent-plugin-claude_code_sessions-<8hex>/state.json` (the plugin has not been loaded under the
new id yet, or the page backend runs first), the first state access through `PageHost` must leave a
byte-equal copy in the new directory and leave the old file and directory as they were, like
`HermesHost` does on load (tests/contract/test_state_takeover.py). A `state.json` already in the new
directory is never overwritten.

Decision [Vorschlag, k128] of the main agent: "the first state access" is a `get` or a `set`, whichever
comes first; the takeover happens before it. The test writer's choice: both are tested, a `get` also
returns the old value. The home is a throwaway under tmp_path (HERMES_HOME set per test), the pinned Hermes
is imported (a missing Hermes fails, no skip). Not exercised on Windows.
"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

OLD_BYTES = b'{"sessions": {"box1": {"3f9a1c20": {"entry": "alpha"}}}, "note": "from the old id"}\n'
NEW_BYTES = b'{"already": "the new one"}\n'


def data_dir(plugin_id):
    return "agent-plugin-%s-%s" % (plugin_id, hashlib.sha256(plugin_id.encode("utf-8")).hexdigest()[:8])


OLD_DIR = data_dir("claude_code_sessions")
NEW_DIR = data_dir("claude-code-sessions")


@pytest.fixture
def hermes_home(tmp_path, monkeypatch):
    home = tmp_path / "hermes-home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home


def put(home, name, content):
    d = home / "plugin-data" / name
    d.mkdir(parents=True)
    (d / "state.json").write_bytes(content)
    return d / "state.json"


def page_host():
    from claude_code_sessions.hermes_host import PageHost

    return PageHost()


def test_the_first_get_through_page_host_copies_the_old_state_and_returns_its_values(hermes_home):
    old = put(hermes_home, OLD_DIR, OLD_BYTES)

    value = page_host().state.get("note")

    new = hermes_home / "plugin-data" / NEW_DIR / "state.json"
    assert value == "from the old id"
    assert new.read_bytes() == OLD_BYTES and old.read_bytes() == OLD_BYTES


def test_the_first_set_through_page_host_keeps_the_old_keys_in_the_new_state(hermes_home):
    old = put(hermes_home, OLD_DIR, OLD_BYTES)

    page_host().state.set("fresh", {"x": 1})

    new = json.loads((hermes_home / "plugin-data" / NEW_DIR / "state.json").read_text(encoding="utf-8"))
    assert new["note"] == "from the old id" and new["sessions"] == {"box1": {"3f9a1c20": {"entry": "alpha"}}}
    assert new["fresh"] == {"x": 1}
    assert old.read_bytes() == OLD_BYTES, "the old file is never changed"


def test_a_state_already_in_the_new_directory_is_never_overwritten_by_page_host(hermes_home):
    old = put(hermes_home, OLD_DIR, OLD_BYTES)
    new = put(hermes_home, NEW_DIR, NEW_BYTES)

    host = page_host()
    assert host.state.get("already") == "the new one" and host.state.get("note") is None

    assert new.read_bytes() == NEW_BYTES and old.read_bytes() == OLD_BYTES


def test_without_an_old_directory_page_host_creates_nothing_old(hermes_home):
    page_host().state.get("anything")

    assert not (hermes_home / "plugin-data" / OLD_DIR).exists()

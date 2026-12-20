"""The plugin's id and display label (card k129, part 1 of k128).

The id is `claude-code-sessions`, the manifest name Hermes keys the plugin on (pinned Hermes v1.0.7:
`hermes_cli/plugins_manifest.py:604-605`, route `/api/plugins/<manifest name>/` in
`web_server_dashboard.py:1525-1529`, the Desktop half's `ctx.rest` and opt-in key on the JS id). It lives in
four places that must agree: `plugin.yaml` `name`, `dashboard/manifest.json` `name`, the default export's
`id` in `desktop/plugin.js` (`const ID`), and `hermes_host.PLUGIN_ID`. The display label is "Claude Code
Sessions" in `plugin.yaml`, `manifest.json` and the Desktop half's `name`.

What does not move with the id (a global replace would break saved choices): the repository's package folder
and import name `claude_code_sessions`, the tool names, the toolset `claude_code_sessions`, the auxiliary task
key `claude_code_sessions_judge`, and the logger names (`hermes_plugins.claude_code_sessions.*`, the module
slug Hermes derives with `-` -> `_`, `plugins_loader.py:927`). What follows the id: the confirmation-gate
key prefix and the header of every wake text (`[claude-code-sessions]`).

No Hermes is started; the files are read as text.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ruamel.yaml import YAML

from fakes import PLUGIN_ID
from claude_code_sessions import tools, watcher

PACKAGE = Path(tools.__file__).resolve().parent
LABEL = "Claude Code Sessions"


def _yaml():
    return YAML(typ="safe").load((PACKAGE / "plugin.yaml").read_text(encoding="utf-8"))


def _manifest():
    return json.loads((PACKAGE / "dashboard" / "manifest.json").read_text(encoding="utf-8"))


def _js_id():
    source = (PACKAGE / "desktop" / "plugin.js").read_text(encoding="utf-8")
    declared = re.search(r"^const ID = '([^']*)'", source, re.M)
    assert declared, "desktop/plugin.js: no `const ID = '...'`"
    assert re.search(r"^\s*id: ID,", source, re.M), "the default export must use ID as its id"
    return declared.group(1)


def test_the_four_places_of_the_id_agree_on_claude_code_sessions():
    from claude_code_sessions import hermes_host
    found = {
        "plugin.yaml name": _yaml()["name"],
        "dashboard/manifest.json name": _manifest()["name"],
        "desktop/plugin.js ID": _js_id(),
        "hermes_host.PLUGIN_ID": hermes_host.PLUGIN_ID,
    }
    assert found == dict.fromkeys(found, "claude-code-sessions"), found
    assert PLUGIN_ID == "claude-code-sessions"


def test_the_display_label_is_claude_code_sessions_in_the_manifests():
    assert _yaml()["label"] == LABEL
    assert _manifest()["label"] == LABEL


def test_the_package_folder_and_the_names_that_stay_do_not_follow_the_id():
    from claude_code_sessions import hermes_host
    assert PACKAGE.name == "claude_code_sessions"
    assert tools.TOOLSET == "claude_code_sessions"
    assert hermes_host.JUDGE_TASK == "claude_code_sessions_judge"
    assert sorted(tools.SCHEMAS) == ["claude_hosts", "claude_inbox", "claude_sessions"]
    assert _yaml()["provides_tools"] == ["claude_hosts", "claude_sessions", "claude_inbox"]
    assert tools.log.name == "claude_code_sessions.tools", "a logger name is the importable module name"


def test_the_wake_header_follows_the_id():
    assert watcher._marked("alpha is done").startswith("[claude-code-sessions] ")


def test_the_shipped_skill_names_the_new_header_and_not_the_old():
    text = (PACKAGE / "skills" / "claude-code-sessions" / "SKILL.md").read_text(encoding="utf-8")
    assert "`[claude-code-sessions]`" in text
    assert "[claude_code_sessions]" not in text

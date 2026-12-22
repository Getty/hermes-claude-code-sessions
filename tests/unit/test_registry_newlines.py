"""k97: every pattern check of the registry rejects a trailing newline, also on load."""
import importlib

import pytest

from claude_code_sessions import registry

GOOD = """\
hosts:
  box1:
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/alpha
    description: d
"""


def write(tmp_path, text):
    path = tmp_path / "claude-code-sessions.yaml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("text, named", [
    (GOOD + '    model: "haiku\\n"\n', "model"),
    (GOOD + "    model: |\n      haiku\n", "model"),   # a YAML block scalar ends in a newline
    (GOOD.replace("  box1:", '  "box1\\n":').replace("host: box1", 'host: "box1\\n"'), "alias"),
    (GOOD.replace("  alpha:", '  "alpha\\n":'), "entry name"),
], ids=["model", "model_block", "host_alias", "entry_name"])
def test_a_field_ending_in_a_newline_is_rejected_on_load_and_named(tmp_path, text, named):
    with pytest.raises(registry.RegistryError) as caught:
        registry.load(write(tmp_path, text))
    assert named in str(caught.value) and "\\n" in str(caught.value), str(caught.value)


@pytest.mark.parametrize("make", [
    lambda: registry.save_host, lambda: registry.save_entry,
], ids=["save_host", "save_entry"])
def test_a_newline_name_is_never_written(tmp_path, make):
    path = write(tmp_path, GOOD)
    save = make()
    value = (registry.Host(alias="box2\n", search_roots=[], commands=["claude"]) if save is registry.save_host
             else registry.Entry(name="beta\n", host="box1", path="/srv/beta", description="d"))
    with pytest.raises(registry.RegistryError):
        save(path, value)
    assert path.read_text(encoding="utf-8") == GOOD


def test_start_refuses_a_model_ending_in_a_newline_before_anything_runs():
    """Pin (green): tools._sessions_start already uses fullmatch; nothing covered it."""
    tools = importlib.import_module("claude_code_sessions.tools")
    with pytest.raises(tools._Done) as caught:   # raised before deps are touched: deps None proves it
        tools._sessions_start({"prompt": "go", "model": "haiku\n"}, None)
    assert caught.value.result["status"] == "rejected"
    assert "model" in caught.value.result["error"]

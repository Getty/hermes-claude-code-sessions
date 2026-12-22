"""k146 (4) and (7): the saved registry file stays loadable and keeps its blank lines."""
import pytest

from claude_code_sessions import registry

ONE_ENTRY = """\
# registry of the test box
hosts:
  box1:
    commands: [claude]
entries:
  # first project
  proj:
    host: box1
    path: ~/dev/proj
    description: a project
"""
TAIL = "settings:\n  reply_wait_s: 30\n"


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("tail", ["", TAIL], ids=["entries_last", "settings_after"])
def test_removing_the_only_entry_below_a_comment_leaves_a_loadable_file(tmp_path, tail, eol):
    path = tmp_path / "registry.yaml"
    path.write_bytes((ONE_ENTRY + tail).replace("\n", eol).encode("utf-8"))
    registry.remove_entry(path, "proj")
    loaded = registry.load(path)
    assert loaded.entries == {} and list(loaded.hosts) == ["box1"]
    assert loaded.settings.reply_wait_s == (30 if tail else 60)
    assert "# registry of the test box" in path.read_text(encoding="utf-8")
    registry.save_entry(path, registry.Entry(name="two", host="box1", path="~/dev/two", description="d"))
    assert list(registry.load(path).entries) == ["two"]


BLANKS = """\
hosts:
  box1:
    commands: [claude]

entries:
  alpha:
    host: box1
    path: /srv/a
    description: a

settings:
  reply_wait_s: 30
"""

CHANGES = {
    "save_host": lambda p: registry.save_host(p, registry.Host(alias="box1", search_roots=[], commands=["claude"])),
    "save_entry": lambda p: registry.save_entry(
        p, registry.Entry(name="alpha", host="box1", path="/srv/a", description="b")),
}


@pytest.mark.parametrize("change", sorted(CHANGES))
def test_a_crlf_file_is_saved_like_the_lf_file_blank_lines_included(tmp_path, change):
    saved = {}
    for eol in ("\n", "\r\n"):
        path = tmp_path / ("registry-%d.yaml" % len(eol))
        path.write_bytes(BLANKS.replace("\n", eol).encode("utf-8"))
        CHANGES[change](path)
        saved[eol] = path.read_bytes()
    assert b"\n\nentries:" in saved["\n"], "the LF file lost the blank line: the comparison proves nothing"
    assert saved["\r\n"] == saved["\n"].replace(b"\n", b"\r\n")

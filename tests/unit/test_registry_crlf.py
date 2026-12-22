"""k124: a saved registry file keeps its own line ending; a mixed one is saved as LF."""
import pytest

from claude_code_sessions import registry
from test_registry import SAMPLE


@pytest.mark.parametrize("eol", ["\r\n", "\n"], ids=["crlf", "lf"])
@pytest.mark.parametrize("change", ["host", "entry", "remove"])
def test_a_saved_file_keeps_its_line_ending(tmp_path, eol, change):
    path = tmp_path / "registry.yaml"
    # a second entry stays on `remove`: removing the last one under a comment is another bug (seen, not k124)
    text = SAMPLE.replace("settings:", "  other:\n    host: box1\n    path: ~/o\n    description: o\nsettings:")
    path.write_bytes(text.replace("\n", eol).encode("utf-8"))
    if change == "host":
        registry.save_host(path, registry.Host(alias="box2", search_roots=["~/dev"], commands=["claude"]))
    elif change == "entry":
        registry.save_entry(path, registry.Entry(name="two", host="box1", path="~/dev/two", description="d"))
    else:
        registry.remove_entry(path, "proj")
    raw = path.read_bytes()
    crlf, lf, cr = raw.count(b"\r\n"), raw.count(b"\n"), raw.count(b"\r")
    want = lf if eol == "\r\n" else 0
    assert (crlf, cr) == (want, want), "mixed or changed line endings: %r" % raw
    registry.load(path)


@pytest.mark.parametrize("first", ["\r\n", "\n"], ids=["crlf_first", "lf_first"])
def test_a_file_with_mixed_line_endings_is_saved_as_lf(tmp_path, first):
    path = tmp_path / "registry.yaml"
    other = "\n" if first == "\r\n" else "\r\n"
    path.write_bytes("".join(line + (first, other)[i % 2] for i, line in enumerate(SAMPLE.splitlines()))
                     .encode("utf-8"))
    registry.save_host(path, registry.Host(alias="box2", search_roots=["~/dev"], commands=["claude"]))
    raw = path.read_bytes()
    assert b"\r" not in raw, "not LF throughout: %r" % raw
    assert "box2" in registry.load(path).hosts

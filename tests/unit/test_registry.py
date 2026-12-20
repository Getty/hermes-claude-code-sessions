"""The registry: one hand-readable YAML file of hosts and entries.

File format (fixed by these tests):

    hosts:                      # alias -> host
      box1:
        search_roots: [~/dev]
        commands: [claude, claude_with_x]
        default_command: claude          # optional, default "claude"
        messenger_command: claude        # optional, default "claude"
    entries:                    # name -> entry
      proj:
        host: box1               # must be a key of `hosts`
        path: ~/dev/proj         # absolute or ~/...
        description: text
        command: claude          # optional, must be in the host's commands
        permission_mode: auto    # optional, one of PERMISSION_MODES
        model: sonnet            # optional
    settings:                   # optional, all keys optional
      reply_wait_s: 60
      messenger_timeout_s: 600

The module is imported inside each test: a missing claude_code_sessions.registry must
fail the tests, not skip them.
"""
import re
from pathlib import Path

import pytest

from fakes import posix_only, write_lf

SAMPLE = """\
# registry of the test box
hosts:
  box1:   # the only box
    search_roots: [~/dev]
    commands: [claude, claude_with_x]
    default_command: claude
    messenger_command: claude
entries:
  # first project
  proj:
    host: box1
    path: ~/dev/proj
    description: a project
settings:
  reply_wait_s: 30
"""


def reg():
    from claude_code_sessions import registry

    return registry


@pytest.fixture
def path(tmp_path):
    return tmp_path / "registry.yaml"


@pytest.fixture
def sample(path):
    write_lf(path, SAMPLE)  # LF, not the platform's newline: tests compare the bytes the plugin rewrites
    return path


def host(alias="box2", **kw):
    r = reg()
    kw.setdefault("search_roots", ["~/dev"])
    kw.setdefault("commands", ["claude"])
    return r.Host(alias=alias, **kw)


def entry(name="other", **kw):
    r = reg()
    kw.setdefault("host", "box1")
    kw.setdefault("path", "~/dev/other")
    kw.setdefault("description", "another one")
    return r.Entry(name=name, **kw)


def test_missing_file_is_empty(path):
    r = reg().load(path)
    assert r.hosts == {} and r.entries == {}
    assert r.settings == reg().Settings()
    assert not path.exists()


def test_load_reads_hosts_entries_and_settings(sample):
    r = reg().load(sample)
    assert r.hosts["box1"] == reg().Host(
        alias="box1", search_roots=["~/dev"], commands=["claude", "claude_with_x"]
    )
    assert r.entries["proj"] == reg().Entry(
        name="proj", host="box1", path="~/dev/proj", description="a project"
    )
    assert r.settings.reply_wait_s == 30
    assert r.settings.messenger_timeout_s == 600


def test_roundtrip_keeps_comments(sample):
    reg().save_entry(sample, entry(command="claude_with_x", permission_mode="plan", model="m1"))
    reg().save_host(sample, host())
    text = sample.read_text()
    for kept in ("# registry of the test box", "# the only box", "# first project"):
        assert kept in text
    r = reg().load(sample)
    assert set(r.hosts) == {"box1", "box2"}
    assert r.entries["other"] == entry(command="claude_with_x", permission_mode="plan", model="m1")
    assert "proj" in r.entries
    reg().remove_entry(sample, "other")
    text = sample.read_text()
    assert "# first project" in text and "other" not in reg().load(sample).entries


def test_save_creates_missing_file_and_leaves_no_temp_files(path):
    reg().save_host(path, host("box1"))
    reg().save_entry(path, entry())
    assert set(reg().load(path).entries) == {"other"}
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_unknown_command_rejected(sample):
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="claude_with_nope"):
        reg().save_entry(sample, entry(command="claude_with_nope"))
    with pytest.raises(reg().RegistryError, match="claude_with_nope"):
        reg().save_host(sample, host("box1", default_command="claude_with_nope"))
    with pytest.raises(reg().RegistryError, match="claude_with_nope"):
        reg().save_host(sample, host("box1", messenger_command="claude_with_nope"))
    assert sample.read_bytes() == before


def test_settings_have_no_hook_timeout_s():
    """k41: the hook's timeout is not a setting of the hosts file (the hook script keeps 600 s)."""
    assert not hasattr(reg().Settings(), "hook_timeout_s")
    assert "hook_timeout_s" not in reg().Settings.__dataclass_fields__


def test_hook_timeout_s_in_a_hosts_file_is_rejected_like_any_unknown_setting(path):
    path.write_text(SAMPLE.replace("  reply_wait_s: 30\n", "  reply_wait_s: 30\n  hook_timeout_s: 300\n"))
    with pytest.raises(reg().RegistryError, match="hook_timeout_s"):
        reg().load(path)


def test_unknown_command_in_hand_edited_file_is_reported_on_load(path):
    path.write_text(SAMPLE.replace("    path: ~/dev/proj\n", "    path: ~/dev/proj\n    command: claude_with_nope\n"))
    with pytest.raises(reg().RegistryError, match="claude_with_nope"):
        reg().load(path)


def test_invalid_yaml_reports_line_and_is_not_overwritten(path):
    path.write_text(SAMPLE + "  bad: [unclosed\n")
    before = path.read_bytes()
    with pytest.raises(reg().RegistryError, match=r"(?i)line\s*\d+"):
        reg().load(path)
    for write in (
        lambda: reg().save_entry(path, entry()),
        lambda: reg().save_host(path, host()),
        lambda: reg().remove_entry(path, "proj"),
    ):
        with pytest.raises(reg().RegistryError):
            write()
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize("alias", ["", "has space", "a/b", "semi;colon", "$(x)", "ümlaut"])
def test_bad_alias_rejected(sample, alias):
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="alias"):
        reg().save_host(sample, host(alias))
    assert sample.read_bytes() == before


@pytest.mark.parametrize("alias", ["box-2", "box_2", "a.b", "B2"])
def test_good_alias_accepted(sample, alias):
    reg().save_host(sample, host(alias))
    assert alias in reg().load(sample).hosts


def test_bad_alias_in_file_is_reported_on_load(path):
    path.write_text(SAMPLE.replace("  box1:", "  'bo x1':", 1))
    with pytest.raises(reg().RegistryError, match="alias"):
        reg().load(path)


def test_permission_mode_outside_list_rejected(sample):
    assert "bypassPermissions" in reg().PERMISSION_MODES and "auto" in reg().PERMISSION_MODES
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="permission_mode"):
        reg().save_entry(sample, entry(permission_mode="yolo"))
    assert sample.read_bytes() == before


@pytest.mark.parametrize("bad", ["relative/dir", "dir", "~other/dir", ""])
def test_path_neither_absolute_nor_home_rejected(sample, bad):
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="path"):
        reg().save_entry(sample, entry(path=bad))
    assert sample.read_bytes() == before


@pytest.mark.parametrize("good", ["/srv/proj", "~/dev/proj"])
def test_absolute_and_home_paths_accepted(sample, good):
    reg().save_entry(sample, entry(path=good))
    assert reg().load(sample).entries["other"].path == good


def test_entry_for_unknown_host_rejected(sample):
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="nohost"):
        reg().save_entry(sample, entry(host="nohost"))
    assert sample.read_bytes() == before


def test_entry_for_unknown_host_in_file_is_reported_on_load(path):
    path.write_text(SAMPLE.replace("    host: box1", "    host: nohost"))
    with pytest.raises(reg().RegistryError, match="nohost"):
        reg().load(path)


def test_defaults(sample):
    e = reg().Entry(name="n", host="box1", path="/x", description="d")
    assert (e.command, e.permission_mode, e.model) == (None, "auto", None)
    h = reg().Host(alias="a", search_roots=[], commands=["claude"])
    assert (h.default_command, h.messenger_command) == ("claude", "claude")


# --- fix round 1 ---


def test_comment_only_file_keeps_comments_after_save_host(path):
    path.write_text("# my notes\n# more\n")
    reg().save_host(path, host("box1"))
    text = path.read_text()
    assert "# my notes" in text and "# more" in text
    assert "box1" in reg().load(path).hosts


@posix_only("Unix mode bits: a Windows file has no 0o644")
def test_file_mode_is_kept_on_replace(sample):
    sample.chmod(0o644)
    reg().save_entry(sample, entry())
    assert sample.stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize("name", ["", "a b;$(x)", "has space", "a/b", "ümlaut"])
def test_bad_entry_name_rejected(sample, name):
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="name"):
        reg().save_entry(sample, entry(name=name))
    assert sample.read_bytes() == before


@pytest.mark.parametrize("name", ["my-proj", "my_proj", "a.b", "P1"])
def test_good_entry_name_accepted(sample, name):
    reg().save_entry(sample, entry(name=name))
    assert name in reg().load(sample).entries


def test_bad_entry_name_in_file_is_reported_on_load(path):
    path.write_text(SAMPLE.replace("  proj:", "  'a b;$(x)':", 1))
    with pytest.raises(reg().RegistryError, match="name"):
        reg().load(path)


@pytest.mark.parametrize("model", ["--evil", "-x", "a b", "a;b", "$(x)", ""])
def test_bad_model_rejected(sample, model):
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="model"):
        reg().save_entry(sample, entry(model=model))
    assert sample.read_bytes() == before


@pytest.mark.parametrize("model", ["haiku", "claude-sonnet-5-5", "claude-opus-5-5[1m]"])
def test_good_model_accepted(sample, model):
    reg().save_entry(sample, entry(model=model))
    assert reg().load(sample).entries["other"].model == model


def test_bad_model_in_file_is_reported_on_load(path):
    path.write_text(SAMPLE.replace("    path: ~/dev/proj\n", "    path: ~/dev/proj\n    model: --evil\n"))
    with pytest.raises(reg().RegistryError, match="model"):
        reg().load(path)


# --- k76: a Windows host (docs/architecture.md 7.2): `os` and `bash` --------------------------

GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"


def test_host_has_os_and_bash_with_posix_defaults():
    h = host()
    assert h.os == "posix" and h.bash is None
    assert "os" in reg().Host.__dataclass_fields__ and "bash" in reg().Host.__dataclass_fields__


def test_a_file_without_os_loads_as_posix(sample):
    h = reg().load(sample).hosts["box1"]
    assert (h.os, h.bash) == ("posix", None)


def test_a_windows_host_roundtrips_with_os_and_bash(path):
    reg().save_host(path, host("win1", os="windows", bash=GIT_BASH))
    text = path.read_text(encoding="utf-8")
    assert "os: windows" in text
    loaded = reg().load(path).hosts["win1"]
    assert (loaded.os, loaded.bash) == ("windows", GIT_BASH)
    assert loaded == host("win1", os="windows", bash=GIT_BASH)


def test_os_is_written_only_for_windows_so_old_files_stay_byte_identical(sample, path):
    before = sample.read_bytes()
    reg().save_host(sample, reg().load(sample).hosts["box1"])
    assert sample.read_bytes() == before
    reg().save_host(path, host("box1"))
    text = path.read_text(encoding="utf-8")
    assert "os" not in re.findall(r"^\s*(\w+):", text, re.M) and "bash" not in text


def test_saving_a_posix_host_over_a_windows_one_drops_os_and_bash(path):
    reg().save_host(path, host("box1", os="windows", bash=GIT_BASH))
    reg().save_host(path, host("box1"))
    text = path.read_text(encoding="utf-8")
    assert "os:" not in text and "bash:" not in text
    assert reg().load(path).hosts["box1"].os == "posix"


def test_an_unknown_os_names_its_line(path):
    path.write_text("hosts:\n  box1:\n    commands: [claude]\n    os: macos\n", encoding="utf-8")
    with pytest.raises(reg().RegistryError) as caught:
        reg().load(path)
    assert "os" in str(caught.value) and "macos" in str(caught.value) and "line 4" in str(caught.value)


def test_a_windows_host_without_bash_is_an_error_naming_a_line(path):
    path.write_text("hosts:\n  win1:\n    commands: [claude]\n    os: windows\n", encoding="utf-8")
    with pytest.raises(reg().RegistryError, match=r"bash.*line \d+|line \d+.*bash"):
        reg().load(path)


def test_saving_invalid_os_or_a_windows_host_without_bash_changes_nothing(sample):
    before = sample.read_bytes()
    with pytest.raises(reg().RegistryError, match="bash"):
        reg().save_host(sample, host("win1", os="windows"))
    with pytest.raises(reg().RegistryError, match="os"):
        reg().save_host(sample, host("win1", os="macos"))
    assert sample.read_bytes() == before


# --- k77: entry paths on a Windows host (docs/architecture.md 7.2 point 4) --------------------
#
# Choices of the test writer (the worker takes them): an entry of a host with `os: windows` is
# stored as `C:/...` (`paths.norm_windows`, tests/unit/test_paths.py) however it is given, on
# save and on load of a hand-written file; `~/...` stays. A path that `norm_windows` rejects
# (relative, UNC, a posix path that is no `/<drive>/...`) is a RegistryError, and nothing is
# written. A posix host is unchanged: `C:/...` stays rejected, `/c/...` stays a plain posix path.
# `search_roots` are not validated or rewritten by the registry (discovery takes them as they are).

WIN_PROJ = "C:/Users/jo/proj"


@pytest.fixture
def winreg(path):
    reg().save_host(path, host("win1", os="windows", bash=GIT_BASH))
    reg().save_host(path, host("box1"))
    return path


@pytest.mark.parametrize("given", [
    r"C:\Users\jo\proj",
    "c:/Users/jo/proj/",
    "/c/Users/jo/proj",
    "C:/Users//jo/./proj",
])
def test_a_windows_entry_is_stored_as_c_colon_slash_whatever_the_spelling(winreg, given):
    reg().save_entry(winreg, entry(name="p", host="win1", path=given))
    assert reg().load(winreg).entries["p"].path == WIN_PROJ
    text = winreg.read_text(encoding="utf-8")
    assert WIN_PROJ in text and "\\" not in text.split("p:")[1].split("settings")[0], text


def test_a_hand_written_windows_path_loads_in_the_one_form(winreg):
    winreg.write_text(winreg.read_text(encoding="utf-8")
                      + "entries:\n  p:\n    host: win1\n    path: 'c:\\Users\\jo\\proj\\'\n    description: d\n",
                      encoding="utf-8")
    assert reg().load(winreg).entries["p"].path == WIN_PROJ


def test_a_tilde_path_on_a_windows_host_stays(winreg):
    reg().save_entry(winreg, entry(name="p", host="win1", path="~/dev/proj"))
    assert reg().load(winreg).entries["p"].path == "~/dev/proj"


@pytest.mark.parametrize("given", [
    "dev/proj", "proj", r"dev\proj", "C:proj", r"\Users\jo", r"\\server\share\proj", "//server/share/proj",
    "/srv/proj", "/home/jo/proj", "C:/..",
])
def test_a_windows_entry_that_is_no_absolute_windows_folder_is_rejected(winreg, given):
    before = winreg.read_text(encoding="utf-8")
    with pytest.raises(reg().RegistryError):
        reg().save_entry(winreg, entry(name="p", host="win1", path=given))
    assert winreg.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("given", ["C:/Users/jo/proj", r"C:\Users\jo\proj", "c:/x"])
def test_the_same_drive_path_on_a_posix_host_is_still_rejected(winreg, given):
    before = winreg.read_text(encoding="utf-8")
    with pytest.raises(reg().RegistryError):
        reg().save_entry(winreg, entry(name="p", host="box1", path=given))
    assert winreg.read_text(encoding="utf-8") == before


def test_a_posix_host_keeps_a_c_directory_path_as_it_is(winreg):
    reg().save_entry(winreg, entry(name="p", host="box1", path="/c/Users/jo/proj"))
    assert reg().load(winreg).entries["p"].path == "/c/Users/jo/proj"


def test_a_hand_written_drive_path_on_a_posix_host_is_an_error_naming_a_line(winreg):
    winreg.write_text(winreg.read_text(encoding="utf-8")
                      + "entries:\n  p:\n    host: box1\n    path: C:/Users/jo/proj\n    description: d\n",
                      encoding="utf-8")
    with pytest.raises(reg().RegistryError) as caught:
        reg().load(winreg)
    assert "line" in str(caught.value).lower()

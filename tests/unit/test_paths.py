"""k77: the one spelling of a Windows folder (docs/architecture.md 7.2 point 4). Not exercised on Windows.

Names fixed by these tests (the worker takes them):
- `claude_code_sessions/paths.py` with `norm_windows(path: str) -> str`; it raises `ValueError`
  (message names the path) for what it cannot place.
- The canonical form is `C:/Users/a/x`: drive letter upper case, forward slashes, no trailing slash
  except the root `C:/`, `.` and doubled separators removed, `..` resolved as text. The case of the
  rest of the path is kept (it is the spelling the user gave; matching decides separately).
- Accepted inputs: `C:\\...`, `c:/...`, `/c/...` (the Git-Bash form). `~` and `~/...` come back unchanged.
- Rejected (ValueError), each a choice of the test writer, not of the maintainer:
  * a relative path, a drive-relative one (`C:x`, bare `C:`) and a rooted one without a drive (`\\Users\\a`):
    no folder the host can tell without a cwd;
  * a UNC path (`\\\\server\\share`, `//server/share`) and `\\\\?\\` paths: Claude Code and Git-Bash
    `cd` do not carry them, and `//x` must not pass as a drive path;
  * a posix path that is not `/<drive letter>/...` (`/home/a`, `/tmp`, `/`, `/cc/x`): not a Windows folder
    (`/tmp` is an MSYS virtual folder);
  * `..` that climbs above the root (`C:/..`): silently clamping to the root would hide a mistake.
"""
import pytest


def norm():
    from claude_code_sessions import paths

    return paths.norm_windows


@pytest.mark.parametrize("given", [
    r"C:\Users\a\x",
    "c:/Users/a/x/",
    "/c/Users/a/x",
    "/C/Users/a/x",
    "C:/Users//a/./x",
    r"C:\Users\a\x" + "\\",
    r"c:\\Users\\a\\x",
    "C:/Users/a/x/.",
    "C:/Users/a/y/../x",
    r"C:\Users\a\y\..\x",
])
def test_every_spelling_of_a_folder_becomes_one(given):
    assert norm()(given) == "C:/Users/a/x"


@pytest.mark.parametrize("given", ["C:\\", "C:/", "c:/", "/c", "/c/", "/C/", "C:/.", r"C:\Users\..", "C:/Users/a/../.."])
def test_the_drive_root_is_c_colon_slash(given):
    assert norm()(given) == "C:/"


def test_other_drives_and_spaces_and_case_of_the_rest_are_kept():
    assert norm()(r"d:\Program Files\My App") == "D:/Program Files/My App"
    assert norm()("/d/Src/Proj") == "D:/Src/Proj"
    assert norm()(r"c:\users\A\Proj") == "C:/users/A/Proj"


@pytest.mark.parametrize("given", ["~", "~/x", "~/dev/proj"])
def test_a_home_path_is_left_as_it_is(given):
    assert norm()(given) == given


@pytest.mark.parametrize("given", [
    "C:/Users/a/x", "C:/", "~/x", "~",
])
def test_normalising_twice_changes_nothing(given):
    assert norm()(norm()(given)) == norm()(given)


@pytest.mark.parametrize("given", [
    "",
    "proj",
    r"dev\proj",
    "./x",
    r"..\x",
    "C:",
    "C:x",
    r"C:x\y",
    r"\Users\a",
    r"\\server\share\x",
    "//server/share/x",
    r"\\?\C:\x",
    "/home/a",
    "/tmp",
    "/",
    "/cc/x",
    "1:/x",
    "C:/..",
    r"C:\Users\..\..\..",
    "C:/Users/a/../../..",
])
def test_what_it_cannot_place_is_a_value_error_naming_the_path(given):
    with pytest.raises(ValueError) as caught:
        norm()(given)
    assert given in str(caught.value) or repr(given) in str(caught.value), caught.value

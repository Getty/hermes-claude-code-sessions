"""The one spelling of a folder on a Windows host (docs/architecture.md 7.2 point 4).

`C:/Users/jo/proj`: drive letter upper case, forward slashes, no trailing slash except the root
`C:/`, `.` and doubled separators removed, `..` resolved as text; the case of the rest is kept. It
is the form of the keys in `~/.claude.json`. `C:\\...`, `c:/...` and Git-Bash's `/c/...` come in;
`~` and `~/...` stay as they are (the host expands them), `~\\...` becomes `~/...`. Nothing here
touches a host.
"""
from __future__ import annotations

import re

_DRIVE = re.compile(r"([A-Za-z]):(.*)", re.DOTALL)
_GIT_BASH = re.compile(r"/([A-Za-z])(/.*)?", re.DOTALL)
_DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/]")


def is_drive_path(path) -> bool:
    """True for an absolute drive path, `C:\\...` or `c:/...` (not Git-Bash's `/c/...`)."""
    return isinstance(path, str) and _DRIVE_PATH.match(path) is not None


def norm_windows(path: str) -> str:
    """`path` in the one form; ValueError naming the path for what no Windows folder can be: a
    relative or drive-relative path (`C:x`), a rooted one without a drive, a UNC or `\\\\?\\` path,
    a posix path that is not `/<drive>/...`, `..` above the root, and a component Win32 would read
    as another folder (k84): one that ends in a dot or a space (Win32 trims them, so `C:/Users/jo.`
    is `C:/Users/jo` to the host) or holds a colon (an NTFS stream, `::$INDEX_ALLOCATION`)."""
    if not isinstance(path, str):
        raise ValueError("not a Windows folder: %r" % (path,))
    if path == "~" or path.startswith(("~/", "~\\")):
        return path.replace("\\", "/")
    text = path.replace("\\", "/")
    if text.startswith(("//?/", "//./")):
        raise ValueError("%r is a Win32 device path (\\\\?\\ or \\\\.\\), not a folder C:/..." % (path,))
    if text.startswith("//"):
        raise ValueError("%r is a UNC path (\\\\server\\share): UNC folders are not supported, only C:/..."
                         % (path,))
    drive = _DRIVE.fullmatch(text)
    bash = _GIT_BASH.fullmatch(text) if drive is None else None
    if drive is not None and drive.group(2).startswith("/"):
        letter, rest = drive.group(1), drive.group(2)
    elif bash is not None:
        letter, rest = bash.group(1), bash.group(2) or "/"
    else:
        raise ValueError("not an absolute Windows folder (C:/... or /c/...): %r" % (path,))
    parts: list[str] = []
    for part in rest.split("/"):
        if part in ("", "."):
            continue
        if ":" in part:
            raise ValueError("%r: the component %r holds a colon (an NTFS stream), no folder name" % (path, part))
        if part != ".." and part.endswith((".", " ")):
            raise ValueError("%r: the component %r ends in a dot or a space, which Win32 trims; the host "
                             "would take another folder" % (path, part))
        if part == "..":
            if not parts:
                raise ValueError("%r climbs above the drive root" % (path,))
            parts.pop()
        else:
            parts.append(part)
    return letter.upper() + ":/" + "/".join(parts)

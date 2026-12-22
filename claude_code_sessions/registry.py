"""The registry: one hand-readable YAML file of hosts and entries (docs/architecture.md 5.2).

The file is read anew on every call. Writers load and validate the whole file first, apply one
change in a ruamel round-trip document (comments stay), validate the result, and replace the
file atomically. An invalid file is reported with its line and never overwritten. Writers in one process
take turns (`_write_lock`); two processes that write at the same moment can still lose one change (k45).
"""
from __future__ import annotations

import io
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import YAMLError

from .paths import is_drive_path, norm_windows

PERMISSION_MODES = ("auto", "manual", "default", "acceptEdits", "dontAsk", "plan", "bypassPermissions")

_ALIAS = re.compile(r"^[A-Za-z0-9._-]+$")
_TOP_KEYS = ("hosts", "entries", "settings")
_HOST_KEYS = ("search_roots", "commands", "default_command", "messenger_command", "os", "bash")
OSES = ("posix", "windows")
_ENTRY_KEYS = ("host", "path", "description", "command", "permission_mode", "model")
_SETTING_KEYS = ("reply_wait_s", "messenger_timeout_s")
_MODEL = re.compile(r"^[A-Za-z0-9._:\[\]/-]+$")

_write_lock = threading.Lock()  # one read-modify-write of the file at a time in this process (k45)
# Waits before os.replace is tried again: on Windows it fails while another process has the file open.
_REPLACE_WAITS_S = (0.05, 0.1, 0.2, 0.4)


class RegistryError(Exception):
    """The registry file or a requested change is invalid; the text names the line or key."""


@dataclass
class Host:
    alias: str
    search_roots: list[str]
    commands: list[str]
    default_command: str = "claude"
    messenger_command: str = "claude"
    os: str = "posix"           # "windows": every call goes through the Windows bootstrap (remote.py)
    bash: str | None = None     # Windows only: the Git-Bash path found at add


@dataclass
class Entry:
    name: str
    host: str
    path: str
    description: str
    command: str | None = None
    permission_mode: str = "auto"
    model: str | None = None


@dataclass
class Settings:
    reply_wait_s: int = 60
    messenger_timeout_s: int = 600


@dataclass
class Registry:
    hosts: dict[str, Host] = field(default_factory=dict)
    entries: dict[str, Entry] = field(default_factory=dict)
    settings: Settings = field(default_factory=Settings)


def _yaml() -> YAML:
    y = YAML()  # round-trip
    y.preserve_quotes = True
    y.width = 4096
    return y


def _where(node, key=None) -> str:
    """' (line N)' for a key of a ruamel mapping, or for the mapping itself."""
    try:
        line = node.lc.key(key)[0] if key is not None else node.lc.line
    except Exception:
        return ""
    return f" (line {line + 1})"


def _parse(path: Path) -> CommentedMap:
    """The round-trip document of `path`; a missing or empty file gives an empty mapping."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return CommentedMap()
    except OSError as e:
        raise RegistryError(f"{path}: cannot read: {e}") from e
    try:
        # ruamel loses the blank lines of a CRLF text (k146); `_write` puts the file's own line ending back
        text = raw.decode("utf-8").replace("\r\n", "\n")
        doc = _yaml().load(text)
    except UnicodeDecodeError as e:
        raise RegistryError(f"{path}: not UTF-8: {e}") from e
    except YAMLError as e:
        mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
        where = f"line {mark.line + 1}, column {mark.column + 1}" if mark else "line unknown"
        problem = getattr(e, "problem", None) or str(e)
        raise RegistryError(f"{path}: invalid YAML at {where}: {problem}") from e
    if doc is None:
        return _comment_only(text)
    if not isinstance(doc, CommentedMap):
        raise RegistryError(f"{path}: the top level must be a mapping (line 1)")
    return doc


def _comment_only(text: str) -> CommentedMap:
    """An empty or comment-only file: ruamel gives None and drops the comments, so parse the
    text with a placeholder key and take the key out again; the comments stay on the mapping."""
    if not text.strip():
        return CommentedMap()
    doc = _yaml().load(text.rstrip("\n") + "\nhosts: {}\n")
    del doc["hosts"]
    return doc


def _section(doc, key: str) -> CommentedMap:
    node = doc.get(key)
    if node is None:
        return CommentedMap()
    if not isinstance(node, CommentedMap):
        raise RegistryError(f"{key}: must be a mapping{_where(doc, key)}")
    return node


def _str(node, key, what: str, *, required: bool = False, default=None):
    value = node.get(key, default)
    if value is None:
        if required:
            raise RegistryError(f"{what}: {key} is required{_where(node)}")
        return None
    if not isinstance(value, str):
        raise RegistryError(f"{what}: {key} must be a string{_where(node, key)}")
    return str(value)


def _str_list(node, key, what: str) -> list[str]:
    value = node.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise RegistryError(f"{what}: {key} must be a list of strings{_where(node, key)}")
    return [str(v) for v in value]


def _unknown_keys(node, allowed, what: str) -> None:
    for k in node:
        if k not in allowed:
            raise RegistryError(f"{what}: unknown key {k!r}{_where(node, k)}")


def _check_alias(alias, where: str = "") -> None:
    if not isinstance(alias, str) or not _ALIAS.fullmatch(alias):
        raise RegistryError(f"alias {alias!r} must match [A-Za-z0-9._-]+{where}")


def _check_host(h: Host, where: str = "") -> None:
    _check_alias(h.alias, where)
    what = f"host {h.alias}"
    for c in h.commands:
        if not c or not isinstance(c, str):
            raise RegistryError(f"{what}: commands must be non-empty strings{where}")
    for key in ("default_command", "messenger_command"):
        value = getattr(h, key)
        if value not in h.commands:
            raise RegistryError(f"{what}: {key} {value!r} is not in commands {h.commands}{where}")
    if h.os not in OSES:
        raise RegistryError(f"{what}: os {h.os!r} must be one of {list(OSES)}{where}")
    if h.os == "windows" and not (isinstance(h.bash, str) and h.bash):
        raise RegistryError(f"{what}: os windows needs bash, the path of Git-Bash{where}")
    if h.os != "windows" and h.bash is not None:
        raise RegistryError(f"{what}: bash is only for os windows{where}")


def _check_entry(e: Entry, hosts: dict[str, Host], where: str = "") -> None:
    what = f"entry {e.name}"
    if not isinstance(e.name, str) or not _ALIAS.fullmatch(e.name):
        raise RegistryError(f"entry name {e.name!r} must match [A-Za-z0-9._-]+{where}")
    if e.host not in hosts:
        raise RegistryError(f"{what}: host {e.host!r} is not in hosts{where}")
    if hosts[e.host].os == "windows":
        if not isinstance(e.path, str) or not (is_drive_path(e.path) or e.path.startswith("~/")):
            raise RegistryError(f"{what}: path {e.path!r} must be a Windows folder C:/... or start with ~/{where}")
    elif not isinstance(e.path, str) or not (e.path.startswith("/") or e.path.startswith("~/")):
        raise RegistryError(f"{what}: path {e.path!r} must be absolute or start with ~/{where}")
    if e.command is not None and e.command not in hosts[e.host].commands:
        raise RegistryError(
            f"{what}: command {e.command!r} is not in the commands of host {e.host} "
            f"{hosts[e.host].commands}{where}"
        )
    if e.model is not None and (e.model.startswith("-") or not _MODEL.fullmatch(e.model)):
        raise RegistryError(
            f"{what}: model {e.model!r} must match [A-Za-z0-9._:[]/-]+ and not start with -{where}"
        )
    if e.permission_mode not in PERMISSION_MODES:
        raise RegistryError(
            f"{what}: permission_mode {e.permission_mode!r} must be one of {list(PERMISSION_MODES)}{where}"
        )


def _entry_path(path, host: Host | None, what: str, where: str = ""):
    """The path an entry of `host` is kept with: on a Windows host `C:/...` (paths.norm_windows),
    `~/...` as it is; elsewhere unchanged (`_check_entry` judges it)."""
    if host is None or host.os != "windows" or not isinstance(path, str):
        return path
    try:
        return norm_windows(path)
    except ValueError as exc:
        raise RegistryError(f"{what}: {exc}{where}") from None


def _build(doc: CommentedMap) -> Registry:
    """Validate a whole document and turn it into a Registry."""
    _unknown_keys(doc, _TOP_KEYS, "registry")
    hosts: dict[str, Host] = {}
    hnode = _section(doc, "hosts")
    for alias, node in hnode.items():
        where = _where(hnode, alias)
        _check_alias(alias, where)
        if not isinstance(node, CommentedMap):
            raise RegistryError(f"host {alias}: must be a mapping{where}")
        what = f"host {alias}"
        _unknown_keys(node, _HOST_KEYS, what)
        os_ = _str(node, "os", what, default="posix")
        if os_ not in OSES:
            raise RegistryError(f"{what}: os {os_!r} must be one of {list(OSES)}{_where(node, 'os')}")
        host = Host(
            alias=str(alias),
            search_roots=_str_list(node, "search_roots", what),
            commands=_str_list(node, "commands", what),
            default_command=_str(node, "default_command", what, default="claude"),
            messenger_command=_str(node, "messenger_command", what, default="claude"),
            os=os_,
            bash=_str(node, "bash", what),
        )
        _check_host(host, where)
        hosts[host.alias] = host

    entries: dict[str, Entry] = {}
    enode = _section(doc, "entries")
    for name, node in enode.items():
        where = _where(enode, name)
        if not isinstance(node, CommentedMap):
            raise RegistryError(f"entry {name}: must be a mapping{where}")
        what = f"entry {name}"
        _unknown_keys(node, _ENTRY_KEYS, what)
        entry = Entry(
            name=str(name),
            host=_str(node, "host", what, required=True),
            path=_str(node, "path", what, required=True),
            description=_str(node, "description", what, required=True),
            command=_str(node, "command", what),
            permission_mode=_str(node, "permission_mode", what, default="auto"),
            model=_str(node, "model", what),
        )
        entry.path = _entry_path(entry.path, hosts.get(entry.host), what, _where(node, "path"))
        _check_entry(entry, hosts, where)
        entries[entry.name] = entry

    snode = _section(doc, "settings")
    _unknown_keys(snode, _SETTING_KEYS, "settings")
    values = {}
    for key in _SETTING_KEYS:
        if key in snode:
            v = snode[key]
            if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
                raise RegistryError(f"settings: {key} must be a positive integer{_where(snode, key)}")
            values[key] = int(v)
    return Registry(hosts=hosts, entries=entries, settings=Settings(**values))


def load(path: Path) -> Registry:
    """Read and validate the whole file; a missing file is an empty registry."""
    path = Path(path)
    try:
        return _build(_parse(path))
    except RegistryError as e:
        if str(e).startswith(str(path)):
            raise
        raise RegistryError(f"{path}: {e}") from e


def _flow(items: list[str]) -> CommentedSeq:
    seq = CommentedSeq(items)
    seq.fa.set_flow_style()
    return seq


def _set(node: CommentedMap, key: str, value) -> None:
    if value is None:
        node.pop(key, None)
    else:
        node[key] = value


def _replace(tmp: str, path: Path) -> None:
    for wait in _REPLACE_WAITS_S:
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, path)


def _line_ending(path: Path) -> str:
    """The line ending `path` is saved with: CRLF when every line of the file has it, else LF (k124)."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return "\n"
    crlf = raw.count(b"\r\n")
    return "\r\n" if crlf and crlf == raw.count(b"\n") else "\n"


def _write(path: Path, doc: CommentedMap) -> None:
    """Validate the document, then replace `path` atomically (temp file in the same folder). The file keeps
    its own line ending."""
    _build(doc)
    eol = _line_ending(path)
    text = io.StringIO()
    _yaml().dump(doc, text)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = os.stat(path).st_mode & 0o7777
    except FileNotFoundError:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        os.chmod(tmp, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline=eol) as f:
            f.write(text.getvalue())
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _edit(path: Path, change) -> None:
    path = Path(path)
    try:
        with _write_lock:
            doc = _parse(path)
            _build(doc)  # the whole file must be valid before anything is written
            change(doc)
            _write(path, doc)
    except RegistryError as e:
        if str(e).startswith(str(path)):
            raise
        raise RegistryError(f"{path}: {e}") from e


def _ensure(doc: CommentedMap, key: str) -> CommentedMap:
    if doc.get(key) is None:
        doc[key] = CommentedMap()
    return doc[key]


def save_host(path: Path, host: Host) -> None:
    """Add or replace a host; comments in the file stay."""
    _check_host(host)

    def change(doc):
        hosts = _ensure(doc, "hosts")
        node = hosts.get(host.alias)
        if not isinstance(node, CommentedMap):
            node = hosts[host.alias] = CommentedMap()
        node["search_roots"] = _flow(list(host.search_roots))
        node["commands"] = _flow(list(host.commands))
        node["default_command"] = host.default_command
        node["messenger_command"] = host.messenger_command
        # Written only for Windows: a posix host's lines stay as they were.
        _set(node, "os", host.os if host.os != "posix" else None)
        _set(node, "bash", host.bash)

    _edit(path, change)


def save_entry(path: Path, entry: Entry) -> None:
    """Add or replace an entry; its host must already be in the file. On a Windows host the path
    is written as `C:/...`."""

    def change(doc):
        host = _build(doc).hosts.get(entry.host)
        path = _entry_path(entry.path, host, f"entry {entry.name}")
        entries = _ensure(doc, "entries")
        node = entries.get(entry.name)
        if not isinstance(node, CommentedMap):
            node = entries[entry.name] = CommentedMap()
        for key in _ENTRY_KEYS:
            _set(node, key, path if key == "path" else getattr(entry, key))

    _edit(path, change)


def remove_entry(path: Path, name: str) -> None:
    """Remove an entry; an unknown name is an error."""

    def change(doc):
        entries = doc.get("entries")
        if not isinstance(entries, CommentedMap) or name not in entries:
            raise RegistryError(f"entry {name!r} does not exist")
        del entries[name]
        if not entries:  # ruamel writes `{}` in the first column below a comment, which is no valid YAML (k146)
            doc["entries"] = None

    _edit(path, change)

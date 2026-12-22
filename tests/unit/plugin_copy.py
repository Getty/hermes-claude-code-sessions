"""The plugin package loaded the way Hermes' loader does it (pinned v1.0.7, plugins_loader.py:943-978): under a
module name, with that name and its submodules evicted first, so a reload is a new module copy."""
import importlib
import importlib.util
import sys
import time
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[2] / "claude_code_sessions"


def evict(name):
    for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
        sys.modules.pop(key, None)


def load(name):
    evict(name)
    spec = importlib.util.spec_from_file_location(name, PACKAGE_DIR / "__init__.py",
                                                  submodule_search_locations=[str(PACKAGE_DIR)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    for sub in ("hermes_host", "overview", "sessions", "tools"):
        importlib.import_module(name + "." + sub)
    return module


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class Ctx:
    plugin_id = "claude-code-sessions"

    def __init__(self):
        self.state = Store()
        self.unload_callbacks = []

    def get_config(self, key, default=None):
        return default

    def on_unload(self, callback):
        self.unload_callbacks.append(callback)

    def register_auxiliary_task(self, *args, **kwargs):
        pass

    def unload(self):
        for callback in self.unload_callbacks:
            callback()


def settles(value, still=0.5, seconds=10.0):
    """True once `value()` has not changed for `still` s, False when it keeps changing for `seconds` s. A slow
    machine only makes a running poll look stopped, never a stopped one look running."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        before = value()
        time.sleep(still)
        if value() == before:
            return True
    return False


REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: d
"""

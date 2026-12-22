"""k156: an entry whose path is a link finds the sessions of the real folder.

Claude Code lists a session with its real folder as cwd, also when it was started through a link. Here
the links are real, the "host" is this machine behind tests/fake_ssh with a throwaway HOME, and its
`claude` is a script that answers `agents --json` from a file and records stop and rm. Host calls are
counted in the log of the fake ssh. Only the messenger and the transcript read are faked in process.
No Claude session. A Windows host is not part of this.
"""
import json
import sys
import time

import pytest

from claude_code_sessions import confirm_gate, messenger, overview, tools, transcript, watcher
from claude_code_sessions.messenger import Delivery
from claude_code_sessions.registry import Entry
from claude_code_sessions.remote import Remote
from fakes import FAKE_SSH, FAKE_SSH_WORDS, posix_only, profile_path_line, write_lf, write_script
from test_tools import ASKED, KEY, SESSION_ID, FakeHermes

pytestmark = posix_only("a symbolic link needs a privilege on Windows")

FAKE_CLAUDE = """#!%(python)s
import os, sys
args = sys.argv[1:]
if args == ["agents", "--json"]:
    sys.stdout.write(open(os.environ["FAKE_AGENTS"], encoding="utf-8").read())
elif args[:1] in (["stop"], ["rm"]):
    with open(os.environ["FAKE_CLAUDE_LOG"], "a") as fh:
        fh.write(" ".join(args) + "\\n")
else:
    sys.exit("unexpected: %%r" %% args)
"""

# ssh that only lets the listing through: whatever else is asked of the host fails.
ONLY_LISTING = """#!%(python)s
import os, sys
if "claude agents --json" in sys.argv[-1]:
    os.execv(sys.executable, [sys.executable, %(fake)r, *sys.argv[1:]])
with open(os.environ["FAKE_SSH_LOG"], "a") as fh:
    fh.write('["refused by the test"]\\n')
sys.stderr.write("ssh: connection reset\\n")
sys.exit(int(os.environ["FAKE_OTHER_RC"]))
"""

OLD, NEW, TREE_ID, PLAIN = "3f9a1c20", "9d42e8a1", "c07be455", "5be0d7f3"
UUIDS = {OLD: "6f0c1d2e-3a4b-4c5d-8e9f-0a1b2c3d4e5f", NEW: "7a1b2c3d-4e5f-4a6b-9c7d-8e9f0a1b2c3d",
         TREE_ID: "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f", PLAIN: "1c2d3e4f-5061-4728-993a-4b5c6d7e8f90"}


class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path.resolve()
        self.home = self.tmp / "home"
        self.real = self.home / "dev" / "proj"
        self.other = self.home / "dev" / "other"
        self.sibling = self.home / "dev" / "proj-other"
        bindir = self.tmp / "bin"
        for folder in (bindir, self.real / "src", self.other / "src", self.sibling, self.home / "links"):
            folder.mkdir(parents=True)
        write_script(bindir / "claude", FAKE_CLAUDE % {"python": sys.executable})
        write_lf(self.home / ".bash_profile", profile_path_line(bindir))
        self.agents, self.claude_log, self.ssh_log = (self.tmp / n for n in ("agents.json", "claude.log", "ssh.log"))
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("FAKE_AGENTS", str(self.agents))
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(self.claude_log))
        monkeypatch.setenv("FAKE_SSH_LOG", str(self.ssh_log))
        monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
        self.ssh = FAKE_SSH_WORDS
        self.hermes = FakeHermes()
        self.registry = self.tmp / "claude-code-sessions.yaml"
        self.deps = tools.Deps(hermes=self.hermes, registry_path=self.registry,
                               remote=lambda alias: Remote(host=alias, ssh=self.ssh))
        self.sent = []
        self.listed({})
        monkeypatch.setattr(tools, "_homes", {})
        monkeypatch.setattr(watcher, "ensure", lambda *a, **k: None)
        monkeypatch.setattr(transcript, "read_result", lambda remote, info, n=3: ["reply of " + info.id])
        monkeypatch.setattr(messenger, "start_delivery", self._start_delivery)

    def _start_delivery(self, remote, target, message, *, command, timeout_s):
        self.sent.append(target)

        class Handle:
            def wait(self, seconds):
                return Delivery(sent=True, reply=None, idle=False, error=None)

            def close(self):
                return self.wait(0)

        return Handle()

    def listed(self, sessions):
        """`claude agents --json` of the host: {short id: cwd}."""
        self.agents.write_text(json.dumps([
            {"id": i, "name": "s-" + i, "cwd": str(cwd), "kind": "interactive", "state": "working",
             "sessionId": UUIDS[i]} for i, cwd in sessions.items()]), encoding="utf-8")

    def entries(self, **paths):
        lines = ["hosts:", "  box1:", '    search_roots: ["~/dev"]', "    commands: [claude]", "entries:"]
        for name, path in paths.items():
            lines += ["  %s:" % name, "    host: box1", "    path: %s" % json.dumps(str(path)), "    description: d"]
        self.registry.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def link(self, name="shortcut", target=None):
        link = self.home / "links" / name
        link.symlink_to(target or self.real)
        return link

    def own(self, short_id):
        watcher.track(self.hermes.state, "box1", short_id, task="t", origin=KEY,
                      entry=Entry(name="proj", host="box1", path=str(self.real), description="d"))

    def call(self, action, **args):
        extra = ASKED if action == "send" else {}
        if action == "send":
            args.setdefault("message", "Stand?")
        return json.loads(tools.claude_sessions({"action": action, **args, **extra}, self.deps,
                                                session_id=SESSION_ID))

    def stopped(self):
        return self.claude_log.read_text().split("\n")[:-1] if self.claude_log.exists() else []

    def calls(self):
        """The command of every host call so far."""
        if not self.ssh_log.exists():
            return []
        return [json.loads(line)[-1] for line in self.ssh_log.read_text().splitlines()]

    def listed_by_entry(self):
        """short id -> entry, as `list` shows the host."""
        out = self.call("list", host="box1")
        [row] = out["hosts"]
        assert "sessions" in row, out
        return {s["id"]: s["entry"] for s in row["sessions"]}


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return Rig(tmp_path, monkeypatch)


def linked(rig, layout):
    """The entry `proj` reaches dev/proj through a link."""
    if layout == "link":
        path = rig.link()
    elif layout == "below":
        path = rig.link("dev", rig.home / "dev") / "proj"
    elif layout == "tilde":
        rig.link()
        path = "~/links/shortcut"
    else:  # nothing of the name may be read by the host's shell
        path = rig.link("my project's $(touch oops) link")
    rig.entries(proj=path)
    return str(path)


LAYOUTS = pytest.mark.parametrize("layout", ["link", "below", "tilde", "quoted"])
BY = pytest.mark.parametrize("by", ["entry", "host_path"])


def place(by, path):
    return {"entry": "proj"} if by == "entry" else {"host": "box1", "path": path}


def cwd_of(rig, where):
    return rig.real if where == "folder" else rig.real / ".claude" / "worktrees" / "w"


WHERE = pytest.mark.parametrize("where", ["folder", "worktree"])


# ---- found through the link ----------------------------------------------------------------------


@LAYOUTS
@BY
@WHERE
def test_send_and_result_by_a_link_reach_the_session(rig, layout, by, where):
    path = linked(rig, layout)
    rig.listed({OLD: cwd_of(rig, where), NEW: rig.sibling, TREE_ID: rig.real / "src"})

    out = rig.call("send", **place(by, path))
    assert out["status"] == "sent" and out["id"] == OLD, out
    out = rig.call("result", **place(by, path))
    assert out["status"] == "ok" and out["id"] == OLD, out
    assert rig.sent == ["s-" + OLD]
    assert not list(rig.tmp.rglob("oops")), "the host's shell ran the path"


@LAYOUTS
@BY
@WHERE
def test_stop_by_a_link_stops_the_session(rig, layout, by, where):
    path = linked(rig, layout)
    rig.listed({OLD: cwd_of(rig, where), NEW: rig.sibling})
    rig.own(OLD)

    out = rig.call("stop", **place(by, path))

    assert out["status"] == "ok" and out["id"] == OLD, out
    assert rig.stopped() == ["stop " + OLD]


@BY
def test_stop_by_a_link_asks_for_a_session_started_by_hand(rig, by):
    path = linked(rig, "link")
    rig.listed({OLD: rig.real})
    out = rig.call("stop", **place(by, path))
    assert out["status"] == "confirm_needed" and out["id"] == OLD, out
    assert rig.stopped() == []


@LAYOUTS
def test_list_and_the_overview_show_the_sessions_under_the_link_entry(rig, layout):
    linked(rig, layout)
    rig.listed({OLD: rig.real, TREE_ID: cwd_of(rig, "worktree"), NEW: rig.sibling, PLAIN: rig.real / "src"})
    expected = {OLD: "proj", TREE_ID: "proj", NEW: None, PLAIN: None}

    assert rig.listed_by_entry() == expected
    out = rig.call("list", entry="proj")
    assert sorted(s["id"] for s in out["hosts"][0]["sessions"]) == sorted([OLD, TREE_ID]), out
    [row] = overview.for_deps(rig.deps).snapshot(force=True)["hosts"]
    assert {s["id"]: s["entry"] for s in row["sessions"]} == expected, row


@pytest.mark.parametrize("by", ["entry", "host_path"])
def test_a_link_and_one_session_each_in_folder_and_worktree_is_ambiguous(rig, by):
    path = linked(rig, "link")
    rig.listed({OLD: rig.real, TREE_ID: cwd_of(rig, "worktree")})
    out = rig.call("send", **place(by, path))
    assert out["status"] == "ambiguous", out
    assert sorted(s["id"] for s in out["sessions"]) == sorted([OLD, TREE_ID])
    assert rig.sent == []


@BY
def test_remove_by_a_link_asks_and_then_removes_the_session(rig, by):
    path = linked(rig, "link")
    rig.listed({OLD: rig.real, NEW: rig.sibling})
    rig.own(OLD)

    out = rig.call("remove", **place(by, path))
    assert out["status"] == "confirm_needed" and out["id"] == OLD, out
    assert rig.stopped() == []
    # the yes, as Hermes passes it on (k50)
    verdict = confirm_gate.pre_tool_call(tool_name="claude_sessions", session_id=SESSION_ID, tool_call_id="call_test",
                                         args={"action": "remove", "confirm": True, **place(by, path)})
    assert verdict and verdict["action"] == "approve", verdict
    out = rig.call("remove", confirm=True, **place(by, path))

    assert out["status"] == "ok" and out["id"] == OLD, out
    assert rig.stopped() == ["rm " + OLD]


def test_an_entry_linking_to_a_worktree_wins_over_the_project_folders_entry(rig):
    worktree = cwd_of(rig, "worktree")
    worktree.mkdir(parents=True)
    rig.entries(proj=rig.real, tree=rig.link("tree", worktree))
    rig.listed({OLD: worktree})

    assert rig.listed_by_entry() == {OLD: "tree"}
    assert rig.call("list", entry="proj")["hosts"][0]["sessions"] == []
    out = rig.call("send", entry="tree")
    assert out["status"] == "sent" and out["id"] == OLD, out


def test_send_by_a_link_entry_leaves_a_linked_worktree_entrys_session(rig):
    worktree = cwd_of(rig, "worktree")
    worktree.mkdir(parents=True)
    rig.entries(proj=rig.link(), tree=rig.link("tree", worktree))
    rig.listed({OLD: rig.real, TREE_ID: worktree})

    out = rig.call("send", entry="proj")
    assert out["status"] == "sent" and out["id"] == OLD, out
    rig.listed({TREE_ID: worktree})
    out = rig.call("send", entry="proj")
    assert out["status"] == "no_session", out


# ---- a link that moves ---------------------------------------------------------------------------


def move(rig, to):
    link = rig.home / "links" / "shortcut"
    link.unlink()
    if to == "other":
        link.symlink_to(rig.other)
    else:  # a plain folder of that name now
        link.mkdir()


@pytest.mark.parametrize("to", ["other", "plain"])
@pytest.mark.parametrize("has_new", [False, True], ids=["nothing_there", "a_session_there"])
@pytest.mark.parametrize("seen_by", ["send", "list"])
@BY
def test_send_after_the_link_moved_never_reaches_the_old_session(rig, to, has_new, seen_by, by):
    path = linked(rig, "link")
    new_cwd = rig.other if to == "other" else path
    rig.listed({OLD: rig.real})
    if seen_by == "send":
        assert rig.call("send", **place(by, path))["id"] == OLD
    else:
        assert rig.listed_by_entry()[OLD] == "proj"
    before = list(rig.sent)
    move(rig, to)
    rig.listed({OLD: rig.real, **({NEW: new_cwd} if has_new else {})})

    out = rig.call("send", **place(by, path))

    assert "s-" + OLD not in rig.sent[len(before):], "sent to the folder the link left: %s" % out
    if has_new:
        assert out["status"] == "sent" and out["id"] == NEW, out
    else:
        assert out["status"] == "no_session", out


@pytest.mark.parametrize("has_new", [False, True], ids=["nothing_there", "a_session_there"])
@pytest.mark.parametrize("seen_by", ["send", "list"])
def test_stop_after_the_link_moved_never_stops_the_old_session(rig, has_new, seen_by):
    path = linked(rig, "link")
    rig.listed({OLD: rig.real})
    rig.own(OLD)
    rig.own(NEW)
    if seen_by == "send":
        assert rig.call("send", **place("entry", path))["id"] == OLD
    else:
        assert rig.listed_by_entry()[OLD] == "proj"
    move(rig, "other")
    rig.listed({OLD: rig.real, **({NEW: rig.other} if has_new else {})})

    out = rig.call("stop", entry="proj")

    assert rig.stopped() == (["stop " + NEW] if has_new else []), out
    assert out["status"] == ("ok" if has_new else "no_session"), out


def test_the_overview_drops_a_moved_link_once_its_lookup_expired(rig):
    linked(rig, "link")
    rig.listed({OLD: rig.real, NEW: rig.other})
    now = [1000.0]
    ov = overview.Overview(rig.deps, clock=lambda: now[0])

    def shown():
        [row] = ov.snapshot(force=True)["hosts"]
        assert row["reachable"], row
        return {s["id"]: s["entry"] for s in row["sessions"]}

    assert shown() == {OLD: "proj", NEW: None}
    move(rig, "other")
    now[0] += overview.LINKS_AGE_S - 1
    assert shown() == {OLD: "proj", NEW: None}, "the lookup was not kept"
    now[0] += 2
    assert shown() == {OLD: None, NEW: "proj"}


# ---- what the lookup may cost --------------------------------------------------------------------


@pytest.mark.parametrize("action", ["send", "result", "stop", "list"])
def test_a_path_that_matches_as_text_costs_no_extra_call(rig, action):
    """Guard."""
    rig.entries(proj=rig.real)
    rig.listed({OLD: rig.real})
    rig.own(OLD)

    out = rig.call(action, entry="proj")

    assert out["status"] in ("sent", "ok"), out
    calls = rig.calls()
    assert "claude agents --json" in calls[0], calls
    if action == "stop":
        assert "claude stop" in calls[1], "a call between the listing and the stop: %s" % calls
    else:
        assert len(calls) == 1, calls


@pytest.mark.parametrize("case", ["link", "link_without_session", "plain_without_session", "dangling"])
def test_the_overview_does_not_ask_one_more_call_per_tick(rig, case):
    if case.startswith("link"):
        linked(rig, "link")
    else:
        rig.entries(proj=rig.real if case == "plain_without_session" else rig.link(target=rig.home / "gone"))
    rig.listed({OLD: rig.real} if case == "link" else {})
    ov = overview.for_deps(rig.deps)

    for _ in range(10):
        [row] = ov.snapshot(force=True)["hosts"]
        assert row["reachable"], row
        assert [s["entry"] for s in row["sessions"]] == (["proj"] if case == "link" else []), row

    assert len(rig.calls()) <= 11, rig.calls()


# ---- a lookup that fails -------------------------------------------------------------------------


@pytest.fixture(params=[255, 1], ids=["ssh_fails", "command_fails"])
def only_listing(rig, monkeypatch, request):
    script = rig.tmp / "only-listing-ssh"
    write_script(script, ONLY_LISTING % {"python": sys.executable, "fake": str(FAKE_SSH)})
    monkeypatch.setenv("FAKE_OTHER_RC", str(request.param))
    rig.ssh = (str(script),)
    return rig


def test_a_failed_lookup_leaves_list_and_send_as_they_were(only_listing):
    """Guard: as today the link entry finds nothing; nothing turns into an error."""
    rig = only_listing
    rig.entries(proj=rig.link(), sib=rig.sibling)
    rig.listed({OLD: rig.real, NEW: rig.sibling})

    assert rig.listed_by_entry() == {OLD: None, NEW: "sib"}
    out = rig.call("send", entry="proj")
    assert out["status"] == "no_session", out
    out = rig.call("send", entry="sib")
    assert out["status"] == "sent" and out["id"] == NEW, out


HANGING_LOOKUP = """#!%(python)s
import os, sys, time
if "claude agents --json" in sys.argv[-1]:
    os.execv(sys.executable, [sys.executable, %(fake)r, *sys.argv[1:]])
with open(os.environ["FAKE_SSH_LOG"], "a") as fh:
    fh.write('["hanging"]\\n')
time.sleep(60)
"""


def test_a_hanging_lookup_leaves_the_overview_inside_its_deadline(rig):
    script = rig.tmp / "hanging-ssh"
    write_script(script, HANGING_LOOKUP % {"python": sys.executable, "fake": str(FAKE_SSH)})
    rig.ssh = (str(script),)
    rig.entries(proj=rig.link(), sib=rig.sibling)
    rig.listed({OLD: rig.real, NEW: rig.sibling})
    ov = overview.Overview(rig.deps, host_deadline_s=4)

    started = time.monotonic()
    [row] = ov.snapshot(force=True)["hosts"]

    assert time.monotonic() - started < 4, row
    assert "hanging" in rig.calls(), "the lookup was not tried"
    assert row["reachable"], row
    assert {s["id"]: s["entry"] for s in row["sessions"]} == {OLD: None, NEW: "sib"}


def test_a_dangling_link_entry_breaks_nothing(rig):
    """Guard."""
    rig.entries(proj=rig.link(target=rig.home / "gone"), sib=rig.sibling)
    rig.listed({NEW: rig.sibling})
    assert rig.listed_by_entry() == {NEW: "sib"}
    assert rig.call("send", entry="proj")["status"] == "no_session"
    assert rig.call("send", entry="sib")["id"] == NEW


# ssh that passes everything through until the flag file is there; then only the listing.
FAILS_ON_DEMAND = """#!%(python)s
import os, sys
if "claude agents --json" not in sys.argv[-1]:
    with open(%(asked)r, "a") as fh:
        fh.write("asked\\n")
    if os.path.exists(%(flag)r):
        sys.exit(255)
os.execv(sys.executable, [sys.executable, %(fake)r, *sys.argv[1:]])
"""


def test_a_failed_lookup_keeps_the_overviews_last_good_answer_until_the_next_try(rig):
    script, flag, asked = (rig.tmp / n for n in ("flaky-ssh", "fail", "asked"))
    write_script(script, FAILS_ON_DEMAND % {"python": sys.executable, "fake": str(FAKE_SSH),
                                            "flag": str(flag), "asked": str(asked)})
    rig.ssh = (str(script),)
    linked(rig, "link")
    rig.listed({OLD: rig.real})
    now = [1000.0]
    ov = overview.Overview(rig.deps, clock=lambda: now[0])

    def after(seconds):
        """(entry of the session, lookups so far)"""
        now[0] += seconds
        [row] = ov.snapshot(force=True)["hosts"]
        assert row["reachable"], row
        return row["sessions"][0]["entry"], len(asked.read_text().splitlines())

    assert after(0) == ("proj", 1)
    flag.touch()
    assert after(overview.LINKS_AGE_S + 1) == ("proj", 2), "the failed lookup replaced the good answer"
    assert after(overview.LINKS_AGE_S - 1) == ("proj", 2), "asked again too soon"
    assert after(2) == ("proj", 3)


def test_a_link_that_leads_nowhere_now_replaces_the_overviews_last_answer(rig):
    """Guard: the host's "no folder" is an answer, not a failed lookup."""
    linked(rig, "link")
    rig.listed({OLD: rig.real})
    now = [1000.0]
    ov = overview.Overview(rig.deps, clock=lambda: now[0])
    [row] = ov.snapshot(force=True)["hosts"]
    assert [s["entry"] for s in row["sessions"]] == ["proj"], row

    link = rig.home / "links" / "shortcut"
    link.unlink()
    link.symlink_to(rig.home / "gone")
    now[0] += overview.LINKS_AGE_S + 1
    [row] = ov.snapshot(force=True)["hosts"]

    assert [s["entry"] for s in row["sessions"]] == [None], row

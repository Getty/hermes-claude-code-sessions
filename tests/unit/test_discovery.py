"""Machine discovery: which Claude commands a host offers, which project folders it holds.

Everything runs through tests/fake_ssh (the "remote" is this machine) with HOME in tmp_path,
so the login shell reads only the throwaway home. Commands the "machine" offers are small
scripts in a bin directory that the throwaway ~/.profile puts on PATH; no real `claude` runs.
The module is imported inside each test: a missing claude_code_sessions.discovery must fail
the tests, not skip them.

Decisions made here (not requirements of the maintainer):
- ack-doctor lines are `wrapper:<name>\\t<status>`, status ok/info/warn; other lines are ignored.
- scan_projects/find_project may return a path as `~/...` or absolute; tests compare after
  expanding a leading `~`.
- max_depth is only checked away from the boundary (a project three levels down is out at
  max_depth=1; a project one level down is in at the default).
"""
import os
import shlex

import pytest

from fakes import bash_path, FAKE_SSH_WORDS, msys_path, only_the_tests_claude_line, profile_path_line, write_lf, write_script


def disc():
    from claude_code_sessions import discovery

    return discovery


def remote_of(alias="box1"):
    from claude_code_sessions.remote import Remote

    return Remote(host=alias, ssh=FAKE_SSH_WORDS)


def host_of(alias, roots):
    from claude_code_sessions.registry import Host

    return Host(alias=alias, search_roots=list(roots), commands=["claude"])


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("FAKE_SSH_MODE", raising=False)
    monkeypatch.delenv("FAKE_SSH_LOG", raising=False)
    return home


@pytest.fixture
def bindir(tmp_path, fake_home):
    """A directory on the login shell's PATH (via the throwaway ~/.profile)."""
    d = tmp_path / "bin"
    d.mkdir()
    write_lf(fake_home / ".profile", only_the_tests_claude_line() + profile_path_line(d))
    return d


def script(bindir, name, body="exit 0"):
    p = bindir / name
    write_script(p, "#!/bin/sh\n" + body + "\n")
    return p


def expand(path, home):
    return bash_path(home) + path[1:] if path.startswith("~") else path


def mkproj(base, rel, lines=("# project",)):
    d = base / rel
    d.mkdir(parents=True)
    (d / "CLAUDE.md").write_text("\n".join(lines) + "\n")
    return d


# --- pure parsing ---------------------------------------------------------------------------

def test_compgen_drops_backups():
    text = "\n".join([
        "claude_with_brain",
        "claude_with_brain.bak-2026-10-03",
        "claude_with_minimax",
        "claude_with_brain",
        "claude_with_Upper",
        "claude_with_",
        "claude_with_x y",
        "claude",
        "other_tool",
        "",
    ])

    assert disc().parse_compgen(text) == ["claude_with_brain", "claude_with_minimax"]


def test_command_re_is_strict():
    rx = disc().COMMAND_RE
    assert rx.match("claude_with_brain_2")
    for bad in ("claude", "claude_with_", "claude_with_a.bak", "claude_with_A", "xclaude_with_a",
                "claude_with_a\nrm"):
        assert not rx.match(bad), bad


def test_ack_doctor_wrapper_lines():
    text = (
        "ack-doctor 1.0\n"
        "wrapper:claude_with_brain\tok\n"
        "wrapper:claude_with_foo\tinfo\n"
        "wrapper:claude_with_bar\twarn\n"
        "agents:team\tok\n"
        "\n"
        "some prose line without a tab\n"
    )

    assert disc().parse_ack_doctor(text) == {
        "claude_with_brain": "ok",
        "claude_with_foo": "info",
        "claude_with_bar": "warn",
    }


# --- discover_commands ----------------------------------------------------------------------

def test_discover_commands_via_compgen(bindir):
    script(bindir, "claude")
    script(bindir, "claude_with_b")
    script(bindir, "claude_with_a")
    script(bindir, "claude_with_a.bak-2026-10-03")

    found = disc().discover_commands(remote_of())

    assert found[0] == "claude"
    assert sorted(found[1:]) == ["claude_with_a", "claude_with_b"]
    assert len(found) == len(set(found))


def test_discover_commands_without_claude(bindir):
    script(bindir, "claude_with_a")

    assert disc().discover_commands(remote_of()) == ["claude_with_a"]


def test_a_claude_on_the_machines_own_path_does_not_reach_the_fake_machine(bindir, fake_home, tmp_path):
    # Git-Bash's login shell keeps the PATH of the Windows machine, where Claude Code may be installed
    # (k127); here the profile puts such a folder on the PATH before the test's own lines.
    machine = tmp_path / "machine"
    machine.mkdir()
    script(machine, "claude")
    script(machine, "claude_with_machine")
    profile = fake_home / ".profile"
    write_lf(profile, 'export PATH="%s:$PATH"\n' % msys_path(machine) + profile.read_text())
    script(bindir, "claude_with_a")

    assert disc().discover_commands(remote_of()) == ["claude_with_a"]


def test_discover_commands_confirms_ack_doctor_entries(bindir):
    script(bindir, "claude")
    script(bindir, "claude_with_a")
    script(bindir, "ack-doctor",
           "printf 'wrapper:claude_with_a\\tok\\nwrapper:claude_with_ghost\\twarn\\n'")

    found = disc().discover_commands(remote_of())

    assert "claude_with_a" in found
    assert "claude_with_ghost" not in found  # listed, but `command -v` finds nothing
    assert len(found) == len(set(found))


# --- scan_projects --------------------------------------------------------------------------

def test_scan_finds_claude_md(fake_home):
    dev = fake_home / "dev"
    mkproj(dev, "alpha", [f"line {n}" for n in range(1, 31)])
    mkproj(dev, "group/beta", ["# beta"])
    mkproj(dev, "d1/d2/d3/d4/d5/too-deep")
    (dev / "no-claude-md").mkdir()
    (dev / "no-claude-md" / "README.md").write_text("x\n")

    found = disc().scan_projects(remote_of(), ["~/dev"])

    by_path = {expand(c.path, fake_home): c for c in found}
    assert sorted(by_path) == [bash_path(dev / "alpha"), bash_path(dev / "group" / "beta")]
    assert by_path[bash_path(dev / "alpha")].claude_md_head.splitlines() == [
        f"line {n}" for n in range(1, 21)
    ]
    assert by_path[bash_path(dev / "group" / "beta")].claude_md_head.splitlines() == ["# beta"]


def test_scan_respects_max_depth(fake_home):
    dev = fake_home / "dev"
    mkproj(dev, "near")
    mkproj(dev, "x/y/far")

    shallow = disc().scan_projects(remote_of(), ["~/dev"], max_depth=1)
    default = disc().scan_projects(remote_of(), ["~/dev"])
    deep = disc().scan_projects(remote_of(), ["~/dev"], max_depth=5)

    assert {expand(c.path, fake_home) for c in shallow} == {bash_path(dev / "near")}
    assert bash_path(dev / "near") in {expand(c.path, fake_home) for c in default}
    assert {expand(c.path, fake_home) for c in deep} == {bash_path(dev / "near"), bash_path(dev / "x/y/far")}


def test_scan_several_roots_and_missing_root(fake_home):
    mkproj(fake_home / "dev", "one")
    mkproj(fake_home / "work", "two")

    found = disc().scan_projects(remote_of(), ["~/dev", "~/work", "~/does-not-exist"])

    assert {expand(c.path, fake_home) for c in found} == {
        bash_path(fake_home / "dev" / "one"), bash_path(fake_home / "work" / "two")}


# --- find_project ---------------------------------------------------------------------------

def test_find_project_ambiguous_returns_all(fake_home):
    mkproj(fake_home / "dev", "proj")
    mkproj(fake_home / "dev", "sub/proj")
    mkproj(fake_home / "work", "proj")
    (fake_home / "dev" / "other").mkdir()
    (fake_home / "dev" / "other" / "proj").mkdir()  # same name, no CLAUDE.md
    mkproj(fake_home / "dev", "projx")              # other name

    remotes = [
        (host_of("one", ["~/dev"]), remote_of("one")),
        (host_of("two", ["~/work"]), remote_of("two")),
    ]
    found = disc().find_project(remotes, "proj")

    assert sorted((alias, expand(path, fake_home)) for alias, path in found) == [
        ("one", bash_path(fake_home / "dev" / "proj")),
        ("one", bash_path(fake_home / "dev" / "sub" / "proj")),
        ("two", bash_path(fake_home / "work" / "proj")),
    ]


def test_find_project_no_match(fake_home):
    mkproj(fake_home / "dev", "proj")

    assert disc().find_project([(host_of("one", ["~/dev"]), remote_of("one"))], "nope") == []


# --- probe_messenger ------------------------------------------------------------------------

def test_probe_messenger_runs_haiku_prompt(bindir, tmp_path):
    seen = tmp_path / "args"
    script(bindir, "claude_with_ok",
           'for a in "$@"; do printf "%%s\\n" "$a"; done > %s' % shlex.quote(msys_path(seen)))

    assert disc().probe_messenger(remote_of(), "claude_with_ok") is True
    assert seen.read_text().splitlines() == ["-p", "--model", "haiku", "answer only OK"]


def test_probe_messenger_false_on_nonzero_exit(bindir):
    script(bindir, "claude_with_bad", "exit 1")

    assert disc().probe_messenger(remote_of(), "claude_with_bad") is False


def test_probe_messenger_false_when_command_missing(bindir):
    assert disc().probe_messenger(remote_of(), "claude_with_nowhere") is False


# --- the boundary to the model's input and to a dead host -------------------------------------

@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b", "proj\nx", None, 5, b"proj"])
def test_find_project_rejects_invalid_name(name, fake_home, tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    mkproj(fake_home / "dev", "proj")

    with pytest.raises(ValueError):
        disc().find_project([(host_of("one", ["~/dev"]), remote_of("one"))], name)

    assert not log.exists() or log.read_text() == ""  # no ssh call was made


@pytest.mark.parametrize("command", ["rm", "foo; rm -rf x", "claude_with_x\n", "", "claude_with_X"])
def test_probe_messenger_rejects_unfit_command(command, bindir, tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    script(bindir, "claude_with_x")  # would succeed if it were run

    assert disc().probe_messenger(remote_of(), command) is False
    assert not log.exists() or log.read_text() == ""


def test_find_project_aborts_on_unreachable_host(fake_home, monkeypatch):
    from claude_code_sessions.remote import RemoteError

    mkproj(fake_home / "dev", "proj")
    monkeypatch.setenv("FAKE_SSH_MODE", "refused")

    with pytest.raises(RemoteError) as info:
        disc().find_project([(host_of("one", ["~/dev"]), remote_of("one"))], "proj")

    assert info.value.host == "one"
    assert info.value.reason == "unreachable"

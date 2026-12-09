"""The Windows-host guide, the skill's pointer to it and the README section (card k78).

Plain text checks, loose on purpose: each asserts that a step is present (case-insensitive key
words), not one exact sentence. The guide is served through Hermes in
tests/contract/test_windows_host_guide_served.py.

Decisions of the test writer (not of the maintainer): the key words below; the README check
accepts either a "Windows host" heading or a pointer to the guide file.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from claude_code_sessions import tools

SKILL_MD = Path(tools.__file__).parent / "skills" / "claude-code-sessions" / "SKILL.md"
MAX_LINES = 120  # same cap as tests/unit/test_skill.py
REPO = Path(tools.__file__).parent.parent
GUIDE = SKILL_MD.parent / "references" / "windows-host.md"
README = REPO / "README.md"
GUIDE_REF = "references/windows-host.md"


@pytest.fixture(scope="module")
def guide() -> str:
    assert GUIDE.is_file(), f"the guide is missing: {GUIDE}"
    return GUIDE.read_text(encoding="utf-8")


def _has(text: str, *words: str) -> bool:
    low = text.lower()
    return all(w.lower() in low for w in words)


def test_skill_points_to_the_guide_and_stays_short():
    text = SKILL_MD.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= MAX_LINES
    pointer = [line for line in text.splitlines() if GUIDE_REF in line]
    assert pointer, f"SKILL.md does not name {GUIDE_REF}"
    assert any("skill_view" in line.lower() for line in pointer), "the pointer line must say to read it via skill_view"
    assert any("windows" in line.lower() for line in pointer), "the pointer line must say it is for setting up a Windows machine"


CHECKS = {
    "OpenSSH Server optional feature": ("OpenSSH.Server",),
    "sshd service set to start automatically": ("sshd", "automatic"),
    "firewall rule": ("firewall",),
    "administrators_authorized_keys for admin accounts": ("administrators_authorized_keys",),
    "user's .ssh/authorized_keys otherwise": (".ssh", "authorized_keys"),
    "DefaultShell needs no change": ("DefaultShell",),
    "shells that work: cmd.exe, PowerShell, Git-Bash": ("cmd.exe", "powershell", "bash"),
    "Git for Windows": ("Git for Windows",),
    "Claude Code (claude.exe)": ("claude.exe",),
    "localhost": ("localhost",),
    "claude_hosts add as the check afterwards": ("claude_hosts", "add"),
    "Hermes runs no admin command, the user does": ("admin",),
    "UNC folders not supported": ("UNC",),
    "claude_with_ wrappers not supported": ("claude_with_",),
}


@pytest.mark.parametrize("step", CHECKS)
def test_guide_carries(guide, step):
    assert _has(guide, *CHECKS[step]), f"the guide lacks: {step} (looked for {CHECKS[step]})"


def _sentences(text: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.:;])\s+", re.sub(r"\s+", " ", text)) if x]


def test_guide_says_hermes_runs_no_admin_command_and_the_user_does(guide):
    # one sentence: Hermes/the plugin does not run the admin steps, and the user runs them
    ok = [
        s for s in re.split(r"(?<=[.])\s+", re.sub(r"\s+", " ", guide))
        if re.search(r"\b(Hermes|the plugin)\b[^.]*\b(runs no|does not run|never runs?|do not run)\b[^.]*\badmin", s, re.I)
        and re.search(r"\b(the user|you|they) (runs?|run)\b", s, re.I)
    ]
    assert ok, "no sentence says that Hermes runs no admin command and that the user runs the steps"


def test_guide_names_the_icacls_line_for_the_admin_keys_file(guide):
    assert re.search(r"icacls[^\n]*administrators_authorized_keys", guide, re.I), (
        "the guide needs an icacls line for administrators_authorized_keys")


def test_guide_names_git_for_windows_as_a_requirement(guide):
    assert any(
        "Git for Windows" in s and re.search(r"\b(needs?|requires?|required|install)", s, re.I) for s in _sentences(guide)
    ), "the guide must say that Git for Windows is needed on the host"


def test_guide_says_the_host_key_is_accepted_once_by_hand(guide):
    assert any(
        re.search(r"host key", s, re.I) and re.search(r"accept", s, re.I) and re.search(r"by hand|once", s, re.I)
        for s in _sentences(guide)
    ), "the guide must say the host key is accepted once by hand"


def test_guide_names_ssh_command_as_the_fallback_for_windows_own_ssh(guide):
    assert any(
        "ssh_command" in s and re.search(r"ssh\.exe|OpenSSH|Windows' own", s) for s in _sentences(guide)
    ), "the guide must name ssh_command as the fallback for Windows' own ssh client"


def test_guide_has_a_ssh_keygen_step(guide):
    assert "ssh-keygen" in guide, "the guide has no ssh-keygen step (generating a key pair)"


def test_guide_says_a_key_with_passphrase_needs_ssh_agent(guide):
    assert any(
        "ssh-agent" in s and re.search(r"passphrase", s, re.I) for s in _sentences(guide)
    ) or re.search(r"passphrase[^\n]*ssh-agent|ssh-agent[^\n]*passphrase", guide, re.I), (
        "the guide must say a key with a passphrase needs ssh-agent (BatchMode cannot prompt)")


@pytest.mark.parametrize("name", ["guide", "readme"])
def test_windows_powershell_as_defaultshell_is_not_claimed_to_work_untested(name, guide):
    text = guide if name == "guide" else README.read_text(encoding="utf-8")
    claims = [s for s in _sentences(text) if "Windows PowerShell" in s and re.search(r"\bwork", s, re.I)]
    assert claims, "no sentence names Windows PowerShell as a DefaultShell that works"
    for s in claims:
        assert re.search(r"not (yet )?(been )?tested|untested|not (yet )?exercised|designed", s, re.I), (
            f"claims Windows PowerShell works without saying it is untested: {s!r}")


IPV4 = re.compile(r"(?<![\w.~])\d{1,3}(\.\d{1,3}){3}(?![\w.]*\d)\b")


def test_ipv4_pattern_skips_the_capability_name_and_catches_addresses():
    assert not IPV4.search("OpenSSH.Server~~~~0.0.1.0")
    assert IPV4.search("ssh user@10.1.2.3")
    assert IPV4.search("host 192.168.0.10 is up")


def test_guide_says_unsupported_things_are_unsupported(guide):
    for word in ("UNC", "claude_with_"):
        lines = [l for l in guide.splitlines() if word in l]
        assert any(re.search(r"not supported|unsupported|no support|do(es)? not work|cannot|can't", l, re.I) for l in lines), (
            f"the guide names {word} but does not say it is not supported (on one line)")


def test_guide_has_no_public_repo_leaks(guide):
    assert not IPV4.search(guide), "an IPv4 address in the guide"
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", guide), "an e-mail address in the guide"
    assert not re.search(r"C:\\Users\\\w+", guide, re.I), "a C:\\Users\\<name> path in the guide"
    assert "/home/" not in guide, "a /home/ path in the guide"


def test_readme_covers_the_windows_host_and_no_longer_contradicts_it():
    text = README.read_text(encoding="utf-8")
    assert re.search(r"^#+\s*Windows host", text, re.I | re.M) or GUIDE_REF in text, (
        "README has neither a 'Windows host' section nor a pointer to the guide file")
    # "Status" says the plugin was not yet exercised on Windows; once the guide exists that sentence
    # must not stand unqualified next to the Windows-host setup. It may stay, but then the README
    # must say what was exercised (a sentence naming the Windows host path) -- here: it must not be
    # the bare 'not yet been exercised' claim.
    assert "not yet been exercised" not in text.lower().replace("**", ""), (
        "README still says Windows 'has not yet been exercised'; reword it next to the Windows-host section")

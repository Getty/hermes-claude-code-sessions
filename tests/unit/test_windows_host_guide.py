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


def _text(name: str, guide: str) -> str:
    return guide if name == "guide" else README.read_text(encoding="utf-8")


# Card k89: Windows PowerShell 5.1 was exercised live from Linux (add, start with the quoting trap,
# send, result, stop, remove) but not the .mcp.json confirm, permission requests, long prompts or
# localhost; pwsh 7 is untested. "Partly tested" is the truth; "works" or "fully tested" is not.
QUALIFIED = r"partly|partially|in part|not (yet )?(fully |been )*(tested|exercised)|untested"


@pytest.mark.parametrize("name", ["guide", "readme"])
def test_windows_powershell_as_defaultshell_is_not_claimed_to_work_untested(name, guide):
    text = _text(name, guide)
    claims = [s for s in _sentences(text) if "Windows PowerShell" in s and re.search(r"\b(work|tested|exercised)", s, re.I)]
    assert claims, "no sentence says how far Windows PowerShell as a DefaultShell was tested"
    for s in claims:
        assert re.search(QUALIFIED, s, re.I), f"claims Windows PowerShell works/is tested without a qualifier: {s!r}"
        assert not re.search(r"(?<!not )(?<!not yet )\bfully (tested|exercised)", s, re.I), (
            f"claims Windows PowerShell is fully tested: {s!r}")


@pytest.mark.parametrize("name", ["guide", "readme"])
def test_windows_powershell_is_said_to_be_partly_tested(name, guide):
    text = _text(name, guide)
    assert any(
        "Windows PowerShell" in s and re.search(r"partly|partially|in part", s, re.I) and re.search(r"tested|exercised", s, re.I)
        for s in _sentences(text)
    ), "no sentence says Windows PowerShell 5.1 is partly tested (the basic flow was exercised)"


@pytest.mark.parametrize("name", ["guide", "readme"])
def test_pwsh_7_is_said_to_be_untested(name, guide):
    text = _text(name, guide)
    assert any(
        re.search(r"pwsh|PowerShell 7", s) and re.search(r"untested|not (yet )?(been )?(tested|exercised)", s, re.I)
        for s in _sentences(text)
    ), "no sentence says PowerShell 7 (pwsh) is untested"


def test_guide_warns_the_admin_keys_file_may_lack_a_final_newline(guide):
    assert re.search(r"(final|trailing|last)[ -]newline|without a (final|trailing|last)? ?newline|no (final|trailing) newline", guide, re.I), (
        "the guide must warn that administrators_authorized_keys may lack a final newline")


def test_guide_says_an_appended_key_must_start_on_a_new_line(guide):
    assert any(
        re.search(r"append|add(ing)? (the|a) key", s, re.I) and re.search(r"new ?line|own line|`n", s, re.I)
        for s in _sentences(guide)
    ), "the guide must say that appending a key has to start a new line (else it glues onto the last key)"


def test_the_add_content_line_in_the_code_block_starts_on_a_new_line(guide):
    # Card k89, review 1: the wording alone passes while the code block still glues the key on.
    blocks = re.findall(r"```[^\n]*\n(.*?)```", guide, re.S)
    lines = [l for block in blocks for l in block.splitlines() if "Add-Content" in l]
    assert lines, "no Add-Content line in a code block of the guide"
    for line in lines:
        m = re.search(r"-Value\s+(\"[^\"]*\"|'[^']*')", line)
        assert m, f"the Add-Content line has no quoted -Value: {line!r}"
        value = m.group(1)[1:-1]
        assert value.startswith(("`r`n", "`n")), (
            f"the Add-Content value must start with a line break (`r`n or `n): {line!r}")


def test_the_key_is_appended_before_the_icacls_line_and_a_new_file_needs_icacls_too(guide):
    low = guide.lower()
    icacls = low.index("icacls.exe")
    append = [m.start() for m in re.finditer(r"add-content|\bappend", low)]
    assert append and min(append) < icacls, (
        "the step that writes or appends to administrators_authorized_keys must come before the icacls line")
    assert any(
        re.search(r"new(ly)? (created )?file|create[sd]? (the|a) (new )?file|file (that )?(is|was) (just |newly )?created|no file yet|does not (yet )?exist", s, re.I)
        and re.search(r"icacls", s, re.I)
        for s in _sentences(guide)
    ), "the guide must say that a newly created administrators_authorized_keys needs the icacls line too"


@pytest.mark.parametrize("name", ["guide", "readme"])
def test_cmd_and_git_bash_are_not_called_fully_tested(name, guide):
    text = re.sub(r"\s+", " ", _text(name, guide))
    assert not re.search(r"(cmd\.exe|git-bash)[^.]*\bfully (tested|exercised)", text, re.I), (
        "cmd.exe / Git-Bash must not be called 'fully tested'; say that every step of the flow ran live")


def test_guide_shows_how_to_accept_the_host_key_without_a_prompt(guide):
    assert "StrictHostKeyChecking=accept-new" in guide, (
        "the guide must show `ssh -o StrictHostKeyChecking=accept-new <host> exit` for accepting the host key once")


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


# Card k90 (step 1, red): on a Windows account that is not an administrator, %USERPROFILE%\.ssh may not
# exist yet, and `Add-Content` does not create a folder. Microsoft's example creates it first with
# `New-Item -Force -ItemType Directory`. Decisions of the test writer: the user-file steps are a code
# block of their own, which sets `$f` to the user's authorized_keys, creates the folder and then appends;
# the admin block (ProgramData\ssh\administrators_authorized_keys) stays as it is, without a New-Item.

def _blocks(guide: str) -> list[str]:
    return re.findall(r"```[^\n]*\n(.*?)```", guide, re.S)


def _is_mkdir_of_dot_ssh(line: str) -> bool:
    return ("New-Item" in line and re.search(r"-Force\b", line) is not None
            and re.search(r"-ItemType\s+Directory\b", line) is not None
            and re.search(r"\$env:USERPROFILE\\\.ssh(?![\\\w])", line) is not None
            and "authorized_keys" not in line)


def test_the_user_key_steps_create_the_ssh_folder_before_the_key_is_appended(guide):
    user_blocks = [b for b in _blocks(guide) if r"$env:USERPROFILE\.ssh\authorized_keys" in b and "Add-Content" in b]
    assert user_blocks, "no code block sets $f to %USERPROFILE%\\.ssh\\authorized_keys and appends with Add-Content"
    for block in user_blocks:
        lines = block.splitlines()
        make = [i for i, l in enumerate(lines) if _is_mkdir_of_dot_ssh(l)]
        add = [i for i, l in enumerate(lines) if "Add-Content" in l]
        assert make, ("the non-admin block never creates the .ssh folder "
                      "(`New-Item -Force -ItemType Directory` on $env:USERPROFILE\\.ssh)")
        assert min(make) < min(add), "the .ssh folder must be created before the Add-Content that appends the key"


def test_the_admin_key_block_stays_as_it_is_without_a_folder_step(guide):
    admin = [b for b in _blocks(guide) if r"ProgramData\ssh\administrators_authorized_keys" in b and "Add-Content" in b]
    assert admin, "the admin block (ProgramData\\ssh\\administrators_authorized_keys with Add-Content) is gone"
    for block in admin:
        assert "New-Item" not in block, "the admin block needs no folder step (C:\\ProgramData\\ssh exists with sshd)"
        assert r"`r`n$k" in block, "the admin block lost its append on a new line"

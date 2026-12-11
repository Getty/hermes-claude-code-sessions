"""k80: `discovery.bash_exists(windows, path) -> bool`, the check that the Git-Bash found in the registry
is a file (docs/architecture.md 7.2 point 1, "Randfälle"). Not exercised on Windows.

The claim of these tests: the check asks the Windows host through `discovery.run_native` (the bootstrap,
a native program), never through `discovery.run` or the bash under test: that bash is the very thing
whose existence is in question. `Completed.rc == 0` means the file exists, any other rc means it does
not; ssh failures (`RemoteError`) are not swallowed into False. The program is the worker's choice; the
path must reach it as part of the argv.
"""
import pytest


def mods():
    from claude_code_sessions import discovery, remote

    return discovery, remote


PATH = r"C:\Program Files\Git\bin\bash.exe"


@pytest.fixture
def native(monkeypatch):
    discovery, remote = mods()
    calls = []
    answer = {"rc": 0}

    def fake_native(rem, argv, **kw):
        calls.append((rem, list(argv)))
        return remote.Completed(answer["rc"], "", "")

    def forbidden(*a, **kw):
        raise AssertionError("bash_exists must not run anything through the bash under test")

    monkeypatch.setattr(discovery, "run_native", fake_native)
    monkeypatch.setattr(discovery, "run", forbidden)
    monkeypatch.setattr(remote, "run", forbidden)
    return calls, answer


def windows():
    return mods()[1].Remote(host="win1", os="windows", bash=None)


def test_bash_exists_exists():
    assert callable(getattr(mods()[0], "bash_exists", None)), "discovery.bash_exists is missing"


def test_rc_0_from_the_native_program_means_the_file_exists(native):
    calls, answer = native
    discovery, _ = mods()
    answer["rc"] = 0
    assert discovery.bash_exists(windows(), PATH) is True
    assert len(calls) == 1
    rem, argv = calls[0]
    assert rem.os == "windows"
    assert PATH in " ".join(argv)


def test_any_other_rc_means_it_does_not(native):
    calls, answer = native
    discovery, _ = mods()
    answer["rc"] = 1
    assert discovery.bash_exists(windows(), PATH) is False
    assert len(calls) == 1


def test_an_ssh_failure_is_not_a_verdict(monkeypatch):
    discovery, remote = mods()

    def broken(rem, argv, **kw):
        raise remote.RemoteError(rem.host, "unreachable", "no route")

    monkeypatch.setattr(discovery, "run_native", broken)
    with pytest.raises(remote.RemoteError):
        discovery.bash_exists(windows(), PATH)


# --- quoting: the path stands in a PowerShell '...' string -------------------------------------

PS_QUOTES = ["'", "\u2018", "\u2019", "\u201a", "\u201b"]
HEAD, TAIL = "if([IO.File]::Exists('", "')){exit 0};exit 1"


def script_of(calls):
    scripts = [a for a in calls[0][1] if a.startswith(HEAD)]
    assert len(scripts) == 1, calls[0][1]
    return scripts[0]


def inner_of(script):
    assert script.startswith(HEAD) and script.endswith(TAIL), script
    return script[len(HEAD):-len(TAIL)]


@pytest.mark.parametrize("quote", PS_QUOTES)
def test_each_powershell_quote_character_in_the_path_is_doubled(native, quote):
    calls, _ = native
    discovery, _ = mods()
    path = "C:\\Users\\O%sBrien\\Git\\bin\\bash.exe" % quote
    discovery.bash_exists(windows(), path)
    inner = inner_of(script_of(calls))
    assert inner == path.replace(quote, quote * 2)
    assert inner.count(quote) == 2


def test_a_path_with_every_quote_character_is_doubled_throughout(native):
    calls, _ = native
    discovery, _ = mods()
    path = "C:\\x" + "".join(PS_QUOTES) + "y\\bin\\bash.exe"
    discovery.bash_exists(windows(), path)
    assert inner_of(script_of(calls)) == "C:\\x" + "".join(q * 2 for q in PS_QUOTES) + "y\\bin\\bash.exe"


def test_an_injection_shaped_path_stays_inside_the_quotes(native):
    calls, _ = native
    discovery, _ = mods()
    path = "');Start-Process calc;('"
    discovery.bash_exists(windows(), path)
    inner = inner_of(script_of(calls))
    # every quote is doubled, so none ends the string early: no lone quote remains in the inner text
    assert inner == "''" + ");Start-Process calc;(" + "''"
    assert "'" not in inner.replace("''", "")

"""k134: the takeover is locked and flagged done only after the copy; it runs in the PageHost's home."""
import threading

from claude_code_sessions import hermes_host
from test_page_host_takeover import NEW_DIR, OLD_BYTES, OLD_DIR, hermes_home, page_host, put  # noqa: F401


def test_a_write_during_the_takeover_does_not_lose_the_old_state(hermes_home, monkeypatch):
    put(hermes_home, OLD_DIR, OLD_BYTES)
    real = hermes_host._take_over_state
    inside, go = threading.Event(), threading.Event()

    def slow(state):
        inside.set()
        go.wait(30)
        real(state)

    monkeypatch.setattr(hermes_host, "_take_over_state", slow)
    host = page_host()
    first = threading.Thread(target=host.state.get, args=("note",))
    second = threading.Thread(target=host.state.set, args=("fresh", 1))
    first.start()
    assert inside.wait(30)
    second.start()
    second.join(0.5)     # with a lock it waits here; without one it has written already
    go.set()
    first.join(30)
    second.join(30)
    assert host.state.get("fresh") == 1
    assert host.state.get("note") == "from the old id", "the old state never arrived"


def test_the_takeover_runs_in_the_page_hosts_home_not_the_callers(hermes_home, tmp_path, monkeypatch):
    """Pin (green today): the process has another HERMES_HOME when the first access happens."""
    put(hermes_home, OLD_DIR, OLD_BYTES)
    host = page_host()
    other = tmp_path / "other-home"
    other.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(other))
    assert host.state.get("note") == "from the old id"
    assert (hermes_home / "plugin-data" / NEW_DIR / "state.json").read_bytes() == OLD_BYTES
    assert not (other / "plugin-data").exists()

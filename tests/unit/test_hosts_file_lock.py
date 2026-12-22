"""k45: two threads of one process that save the hosts file at once lose nothing; os.replace is retried
on PermissionError, a bounded number of times. Writers in two processes are not covered (card decision).

The two writers stop after they have read the file until the other one has read it too, or for half a
second: without a lock both read the same file and one change is lost; with a lock the second one cannot
read before the first is done, so the first waits out its half second.
"""
import os
import threading

import pytest

from claude_code_sessions import registry

REGISTRY = "hosts:\n  box1:\n    commands: [claude]\n"


def entry(name="alpha"):
    return registry.Entry(name=name, host="box1", path="/srv/" + name, description="d")


def at_once(monkeypatch, *writes):
    real, barrier = registry._parse, threading.Barrier(len(writes))

    def parse(path):
        doc = real(path)
        if threading.current_thread().name.startswith("writer"):
            try:
                barrier.wait(0.5)
            except threading.BrokenBarrierError:
                pass
        return doc

    monkeypatch.setattr(registry, "_parse", parse)
    errors = []

    def run(write):
        try:
            write()
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(write,), name="writer-%d" % n) for n, write in enumerate(writes)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not any(thread.is_alive() for thread in threads) and errors == [], errors


@pytest.fixture
def path(tmp_path):
    made = tmp_path / "claude-code-sessions.yaml"
    made.write_text(REGISTRY, encoding="utf-8")
    return made


def test_two_threads_that_save_entries_at_once_keep_both(path, monkeypatch):
    at_once(monkeypatch, lambda: registry.save_entry(path, entry("alpha")),
            lambda: registry.save_entry(path, entry("beta")))
    assert sorted(registry.load(path).entries) == ["alpha", "beta"]


def test_a_host_and_an_entry_saved_at_once_are_both_kept(path, monkeypatch):
    host = registry.Host(alias="box2", search_roots=[], commands=["claude"])
    at_once(monkeypatch, lambda: registry.save_host(path, host), lambda: registry.save_entry(path, entry()))
    loaded = registry.load(path)
    assert sorted(loaded.hosts) == ["box1", "box2"] and sorted(loaded.entries) == ["alpha"]


def refusing(monkeypatch, times):
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= times:
            raise PermissionError(13, "the file is open in another process")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    return calls


def test_a_replace_refused_twice_is_tried_again(path, monkeypatch):
    refusing(monkeypatch, 2)
    registry.save_entry(path, entry())
    assert "alpha" in registry.load(path).entries


def test_a_replace_that_stays_refused_fails_leaves_the_file_and_no_temp_file(path, monkeypatch):
    calls = refusing(monkeypatch, 10_000)
    with pytest.raises(PermissionError):
        registry.save_entry(path, entry())
    assert 1 < len(calls) < 100, "not retried, or without bound: %d calls" % len(calls)
    assert path.read_text(encoding="utf-8") == REGISTRY
    assert [p.name for p in path.parent.iterdir()] == [path.name]

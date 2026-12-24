"""The setting `page_title`: the page's name in the sidebar and its heading, read by both hosts and carried by
`/overview` and `/events`."""
import pytest

pytest.importorskip("fastapi")

from claude_code_sessions import hermes_host  # noqa: E402

from test_k159_socket import frame_with, served, socket  # noqa: E402,F401  (served: fixture)
from test_overview import parts, world  # noqa: E402,F401  (fixtures)
from test_ssh_command import ctxs, home, schema  # noqa: E402,F401  (fixtures)

DEFAULT = "Claude Code Sessions"


def test_the_schema_shows_the_default():
    assert schema()["page_title"]["default"] == DEFAULT == hermes_host.PAGE_TITLE_DEFAULT


@pytest.mark.parametrize("value, title", [
    ("Agents", "Agents"), ("  My \n agents ", "My agents"), ("", DEFAULT), ("  ", DEFAULT), (None, DEFAULT),
    (7, DEFAULT), (["a"], DEFAULT), ("x" * 41, "x" * 40)])
def test_both_hosts_read_the_setting(home, ctxs, monkeypatch, value, title):
    assert hermes_host.HermesHost(ctxs({"page_title": value})).page_title() == title
    monkeypatch.setattr(hermes_host, "_plugin_setting", lambda key, default: {"page_title": value}[key])
    assert hermes_host.PageHost().page_title() == title


def test_unset_is_the_default(home, ctxs):
    assert hermes_host.HermesHost(ctxs()).page_title() == DEFAULT
    assert hermes_host.PageHost().page_title() == DEFAULT


@pytest.mark.parametrize("view", ["", "?view=standby"])
def test_the_page_gets_the_name_and_an_open_socket_a_new_one(served, monkeypatch, view):
    name = {"now": "Agents"}
    monkeypatch.setattr(served["ov"].deps.hermes, "page_title", lambda: name["now"], raising=False)
    assert served["client"].get("/overview" + view).json()["title"] == "Agents"
    with socket(served, "/events" + view) as next_frame:
        assert next_frame()["title"] == "Agents"
        name["now"] = "Workers"
        frame_with(next_frame, lambda f: f["title"] == "Workers")


def test_an_unreadable_setting_leaves_the_name_out(served, monkeypatch):
    def broken():
        raise OSError("config.yaml")
    monkeypatch.setattr(served["ov"].deps.hermes, "page_title", broken, raising=False)
    got = served["client"].get("/overview").json()
    assert "title" not in got and got["hosts"]

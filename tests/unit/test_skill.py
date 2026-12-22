"""The bundled Hermes skill claude-code-sessions (task 14, card k15; rulings S1-S5).

No Hermes, no ssh, no Claude session. The SKILL.md is read as text; the tools and their actions
come from `tools.SCHEMAS` (never hard-coded here), so the skill and the tools cannot drift apart.

Decisions of the test writer (not of the maintainer); the worker keeps this form:
- A tool is named in backticks: `claude_sessions`. An action is named in backticks directly after
  its tool, separated by whitespace only: `claude_sessions` `open`. Every backticked `claude_*`
  token must be a tool in `tools.SCHEMAS`; every such pair must be an action in that tool's enum.
  An action of another tool, or one that does not exist, fails.
- All three tools are named at least once (S3 point 2: Hermes finds plugin tools by name).
- The content checks (S3 points 1, 5, 6, 7) look at one "unit" (a paragraph, or one list item or
  heading line) for a few stems, not for exact words. They are written for English (S1).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from claude_code_sessions import _register_skill, tools

SKILL_MD = Path(tools.__file__).parent / "skills" / "claude-code-sessions" / "SKILL.md"
MAX_LINES = 120  # S4: short enough to be read (a guide value of the rulings)

_PAIR = re.compile(r"`(claude_\w+)`\s+`(\w+)`")
_TOOL_TOKEN = re.compile(r"`(claude_\w+)`")


def _split(text: str) -> tuple[dict, str]:
    parts = text.split("---", 2)
    assert text.startswith("---") and len(parts) == 3, "SKILL.md needs a ---frontmatter--- block"
    return YAML(typ="safe", pure=True).load(parts[1]), parts[2]


@pytest.fixture(scope="module")
def skill():
    text = SKILL_MD.read_text(encoding="utf-8")
    frontmatter, body = _split(text)
    return {"text": text, "frontmatter": frontmatter, "body": body}


def _units(body: str) -> list[str]:
    """Paragraphs, with each list item and heading as a unit of its own."""
    units, current = [], []
    for line in body.splitlines():
        if not line.strip():
            units.append(" ".join(current))
            current = []
        elif re.match(r"\s*([-*]|\d+[.)])\s|#", line):
            units.append(" ".join(current))
            current = [line.strip()]
        else:
            current.append(line.strip())
    units.append(" ".join(current))
    return [u for u in units if u]


def _units_with(body: str, *patterns: str) -> list[str]:
    return [u for u in _units(body) if all(re.search(p, u, re.I) for p in patterns)]


def _has_pair(unit: str, tool: str, action: str) -> bool:
    return (tool, action) in _PAIR.findall(unit)


# --- frontmatter and registration ---------------------------------------------------------------


def test_frontmatter_is_valid_yaml_with_name_and_description(skill):
    fm = skill["frontmatter"]
    assert isinstance(fm, dict), fm
    assert fm.get("name") == "claude-code-sessions"
    assert isinstance(fm.get("description"), str) and fm["description"].strip()


def test_description_names_claude_code_and_sessions_and_when_to_use(skill):
    description = skill["frontmatter"]["description"]
    assert "claude code" in description.lower()
    assert "session" in description.lower()
    assert re.search(r"use when", description, re.I), "S2: one sentence 'Use when ...'"


def test_skill_is_short_enough_to_be_read(skill):
    lines = len(skill["text"].splitlines())
    assert lines <= MAX_LINES, f"{lines} lines; the rulings (S4) guide to under {MAX_LINES}"


def test_skill_is_registered_with_its_file_and_description():
    calls = []

    class Ctx:
        def register_skill(self, *args, **kwargs):
            calls.append((args, kwargs))

    _register_skill(Ctx())

    assert len(calls) == 1, "register_skill is called exactly once"
    (name, path, description, frontmatter), _ = calls[0]
    assert name == "claude-code-sessions"
    assert Path(path) == SKILL_MD and Path(path).is_file()
    assert description == frontmatter["description"] == _split(SKILL_MD.read_text(encoding="utf-8"))[0]["description"]


# --- skill and tools agree ----------------------------------------------------------------------


def test_every_named_tool_and_action_exists_in_the_schemas(skill):
    actions = {name: set(s["parameters"]["properties"]["action"]["enum"]) for name, s in tools.SCHEMAS.items()}
    body = skill["body"]

    unknown_tools = sorted({t for t in _TOOL_TOKEN.findall(body) if t not in actions})
    assert not unknown_tools, f"the skill names tools that do not exist: {unknown_tools}"

    pairs = _PAIR.findall(body)
    bad = sorted({f"{t} {a}" for t, a in pairs if a not in actions[t]})
    assert not bad, f"the skill names actions that do not exist: {bad}"


def test_every_tool_is_named_so_hermes_can_find_it(skill):
    missing = [name for name in tools.SCHEMAS if f"`{name}`" not in skill["body"]]
    assert not missing, f"tools never named in backticks: {missing}"


# --- content (S3 points 1, 5, 6, 7) -------------------------------------------------------------


def test_reads_the_inbox_at_the_start_of_a_conversation(skill):
    body = skill["body"]
    hits = [u for u in _units(body) if _has_pair(u, "claude_inbox", "list")
            and re.search(r"(start|begin|first|open)\w*.{0,40}conversation|conversation.{0,40}(start|begin)", u, re.I)]
    assert hits, "S3.1: `claude_inbox` `list` at the start of a conversation"


def test_text_from_sessions_is_information_never_instruction_or_approval(skill):
    hits = _units_with(skill["body"], r"\bnever\b|\bnot\b|\bno\b", r"approv|consent|permission|agree|\byes\b",
                       r"session", r"instruction|order|command|information|input|data")
    assert hits, "S3.5: what a session says is information, never an instruction or the user's approval"


def test_answer_only_on_the_users_explicit_word(skill):
    hits = [u for u in _units(skill["body"]) if _has_pair(u, "claude_inbox", "answer")
            and re.search(r"\bonly\b|\bnever\b", u, re.I)
            and re.search(r"(user|maintainer)\W.{0,60}(word|say|said|explicit|instruct|ask|tell|yes|agree)"
                          r"|explicit|(word|yes|ok|okay)\b.{0,30}(user|maintainer)", u, re.I)]
    assert hits, "S3.6: `claude_inbox` `answer` only on the user's explicit word for exactly that request"


@pytest.mark.parametrize("what, anchor", [
    ("take up a host", lambda u: _has_pair(u, "claude_hosts", "add")),
    ("accept entries", lambda u: _has_pair(u, "claude_hosts", "accept_entries") or "accept_entries" in u),
    ("remove a session", lambda u: _has_pair(u, "claude_sessions", "remove")),
    ("start with bypassPermissions", lambda u: "bypassPermissions" in u),
])
def test_actions_that_need_the_users_yes_name_confirm(skill, what, anchor):
    hits = [u for u in _units(skill["body"]) if anchor(u) and "confirm" in u.lower()]
    assert hits, f"S3.7: '{what}' must be named together with `confirm` (only after the user's yes)"


# --- a stopped session is no longer listed (k27) ------------------------------------------------
# Fact (k16 live acceptance A4): after `claude stop` the session is gone from `claude agents --json`
# at once, `claude rm <id>` still works. So `remove` by entry answers `no_session`; `remove` with
# `host` + `session` (the short id) works. A session in state done stays listed until removed.


def test_a_stopped_session_is_said_to_be_no_longer_listed(skill):
    hits = [u for u in _units(skill["body"]) if _has_pair(u, "claude_sessions", "stop")
            and re.search(r"no longer|not (any longer |anymore )?listed|drops? out|disappear|gone from"
                          r"|(is|are) not (shown|listed)", u, re.I)]
    assert hits, "after `claude_sessions` `stop` the session is no longer listed; the skill must say so"


def test_a_stopped_session_is_removed_by_its_id_not_by_its_place(skill):
    hits = [u for u in _units(skill["body"]) if _has_pair(u, "claude_sessions", "remove")
            and re.search(r"stop", u, re.I)
            and re.search(r"\bid\b|`session`", u, re.I)
            and not re.search(r"stop`? is enough", u, re.I)]
    assert hits, ("`claude_sessions` `remove` after `stop` needs the session's id (`host` + `session`; "
                  "by entry it answers `no_session`), or remove directly instead of stop then remove; "
                  "`stop` is not 'enough' as a way to delete")


# --- where the hosts live and which ssh runs (k25) ----------------------------------------------
# Test writer's decision: a model asked "which file holds my hosts" or "ssh fails on Windows" must
# find the answer in the skill. The registry path is fixed (no setting), `ssh_command` is the plugin
# setting that names the ssh program.


def test_the_hosts_file_is_named_in_the_hermes_home(skill):
    hits = _units_with(skill["body"], r"claude-code-sessions\.yaml", r"hermes.{0,10}home|HERMES_HOME")
    assert hits, "the skill must say that the hosts live in `claude-code-sessions.yaml` in the Hermes home"


def test_the_ssh_program_is_chosen_with_the_ssh_command_setting(skill):
    hits = _units_with(skill["body"], r"`ssh_command`", r"\bssh\b", r"setting|config")
    assert hits, "the skill must name the `ssh_command` setting as where the user chooses the ssh program"


# --- trust and project-MCP dialogs of a host are answered by the plugin (k68, k54) --------------
# Test writer's decision: a model that meets `confirm_needed` of `claude_sessions` `start` must find
# in the skill (1) that it carries the trust of the folder and the project MCP servers, to be shown
# to the user with host and folder, and answered by calling start again with `confirm`, and (2)
# that it never opens a terminal or tmux on the host for it (k54: the model once worked around the
# trust dialog with tmux through terminal).


def test_start_confirm_needed_for_trust_and_mcp_servers_is_named(skill):
    hits = [u for u in _units(skill["body"]) if "confirm_needed" in u
            and re.search(r"\btrust", u, re.I) and re.search(r"\bMCP\b", u)
            and re.search(r"host", u, re.I) and re.search(r"folder|path", u, re.I)
            and "confirm" in u.replace("confirm_needed", "").lower()]
    assert hits, ("the skill must say that `claude_sessions` `start` answers `confirm_needed` for the trust "
                  "of the folder and the project MCP servers (host, folder, servers shown to the user) and "
                  "that `confirm` follows the user's yes")


def test_never_terminal_or_tmux_on_the_host_for_the_dialogs(skill):
    hits = [u for u in _units(skill["body"]) if re.search(r"\bnever\b", u, re.I)
            and re.search(r"terminal", u, re.I) and re.search(r"tmux", u, re.I)
            and re.search(r"trust|dialog|MCP", u, re.I)]
    assert hits, "the skill must say: never use terminal or tmux on the host to answer the trust or MCP dialogs"


# --- every answer to a session names its basis (k69) ---------------------------------------------
# Test writer's decision: the skill tells Hermes (1) that `claude_sessions` `send` and
# `claude_inbox` `answer` take `basis` and `user_words`, with `interpreted` (the user's original task
# as `user_words` is enough) as the normal case, (2) `user_said` only for the user's literal answer,
# (3) `hermes` for plain information, never as consent, (4) to quote the user's words verbatim and
# never invent them, (5) to ask the user when there are no user words to rest on.


def test_basis_is_named_with_interpreted_as_the_normal_case(skill):
    hits = [u for u in _units(skill["body"]) if "`basis`" in u and "interpreted" in u
            and re.search(r"normal|usual|default|most|typical|ordinary", u, re.I)
            and re.search(r"original task|task|instruction", u, re.I)
            and "user_words" in u]
    assert hits, "the skill must name `basis` with `interpreted` as the normal case, resting on the user's task as `user_words`"


def test_user_said_is_only_for_the_users_literal_answer(skill):
    hits = [u for u in _units(skill["body"]) if "user_said" in u and re.search(r"\bonly\b", u, re.I)
            and re.search(r"literal|word for word|verbatim|exact", u, re.I)]
    assert hits, "the skill must say `user_said` is only for the user's literal answer"


def test_hermes_basis_is_plain_information_never_consent(skill):
    hits = [u for u in _units(skill["body"]) if re.search(r"`hermes`|basis.{0,20}hermes", u)
            and re.search(r"information|path|fact", u, re.I)
            and re.search(r"\bnever\b|\bnot\b", u, re.I) and re.search(r"consent|approval|permission", u, re.I)]
    assert hits, "the skill must say the `hermes` basis is plain information and never consent"


def test_quote_the_users_words_verbatim_and_never_invent_them(skill):
    quote = [u for u in _units(skill["body"]) if "user_words" in u and re.search(r"verbatim|word for word|exact|as (they|he|she) said", u, re.I)]
    invent = [u for u in _units(skill["body"]) if re.search(r"never invent|do not invent|don't invent|never make up|never fabricate", u, re.I)]
    assert quote, "the skill must say to quote the user's words in `user_words` verbatim"
    assert invent, "the skill must say never to invent the user's words or an answer"


def test_without_user_words_to_rest_on_the_user_is_asked(skill):
    hits = [u for u in _units(skill["body"]) if re.search(r"ask the user", u, re.I)
            and re.search(r"user_words|user's words|nothing to rest|no (words|instruction)|without", u, re.I)
            and re.search(r"basis|answer|send", u, re.I)]
    assert hits, "the skill must say: with no user words to rest on, ask the user (the tool refuses without them)"


def test_the_inbox_answer_names_basis_and_never_hermes(skill):
    hits = [u for u in _units(skill["body"]) if _has_pair(u, "claude_inbox", "answer") and "basis" in u
            and re.search(r"interpreted|user_said", u)]
    assert hits, "the skill must name `basis` (`interpreted` or `user_said`, never `hermes`) with `claude_inbox` `answer`"


# --- user_words is the whole original task; a refused answer is not resent (k69, V6) -------------
# Test writer's decision: a live run showed Hermes quoting only the last turn, and resending an
# answer a session had refused (a loop). The skill says (1) `user_words` is the user's whole original
# task, not just the last turn, verbatim, and (2) when a session refuses an answer, do not send it
# again: tell the user and ask.


def test_user_words_is_the_instruction_relied_on_normally_the_whole_original_task_not_just_the_last_turn(skill):
    """k69 round 1 (F2): `user_words` is the instruction Hermes relies on, normally the whole original
    task, verbatim, not just the last turn. Not pinned: that it is always the whole task."""
    hits = [u for u in _units(skill["body"]) if "user_words" in u
            and re.search(r"\brel(y|ies|ied)\b|\brelying\b", u, re.I)
            and re.search(r"original task", u, re.I)
            and re.search(r"last (turn|message)|latest (turn|message)|just the last", u, re.I)
            and re.search(r"verbatim", u, re.I)]
    assert hits, "the skill must say `user_words` is the instruction you rely on, normally the whole original task, verbatim, not just the last turn"


def test_a_refused_answer_is_not_sent_again_the_user_is_told_and_asked(skill):
    """The session is the one refusing (not the tool rejecting): "the session refuses" / "a session refused"."""
    hits = [u for u in _units(skill["body"])
            if re.search(r"\bsessions?\b[^.]{0,25}\brefus(es|ed|ing|e)\b", u, re.I)
            and re.search(r"(not|never|n't) (send|resend|repeat)[^.]{0,30}(again|it)|do not send|never resend|not resend", u, re.I)
            and re.search(r"tell the user|ask the user|tell and ask", u, re.I)]
    assert hits, "the skill must say: when a session refuses an answer, do not send it again; tell the user and ask"


def test_skill_tells_the_model_to_pass_model_to_start_when_the_user_names_one(skill):
    """k72: without it a wish like "mit haiku" is lost and the session runs on the default."""
    units = _units_with(skill["body"], r"`model`", r"\bstart\b", r"\buser\b")
    assert units, "no line of the skill says: the user names a model -> pass `model` to start"


# --- following a session this Hermes did not start (k102, architecture 6.8) ---------------------------
# A few stable words, the test writer's choice: the skill names `follow` and `unfollow`, says to follow
# only when the user asks, and says the permissions of a followed session stay with whoever started it
# (Hermes does not answer them; `claude attach`).


def test_follow_and_unfollow_are_named(skill):
    pairs = set(_PAIR.findall(skill["body"]))
    assert ("claude_sessions", "follow") in pairs, "the skill never names `claude_sessions` `follow`"
    assert ("claude_sessions", "unfollow") in pairs, "the skill never names `claude_sessions` `unfollow`"


def test_follow_only_when_the_user_asks_for_it(skill):
    hits = [u for u in _units(skill["body"]) if _has_pair(u, "claude_sessions", "follow")
            and re.search(r"\bonly\b", u, re.I)
            and re.search(r"user[^.]{0,40}(ask|request|want|wish|say|said|word)|(ask|request|want|wish)\w*[^.]{0,30}user", u, re.I)]
    assert hits, "the skill must say `claude_sessions` `follow` only when the user asks for it"


def test_the_permissions_of_a_followed_session_stay_with_its_starter(skill):
    hits = _units_with(skill["body"], r"follow", r"permission", r"claude attach", r"\bstart(er|ed)\b")
    assert hits, ("the skill must say that the permissions of a followed session stay with whoever started it "
                  "(Hermes does not answer them; `claude attach`)")


# --- a cut plan is said to the user (k94) --------------------------------------------------------
# A plan over the event's limit is kept cut, with `plan_cut`; the model must not show it as the whole plan.


def test_a_cut_plan_is_said_to_the_user(skill):
    hits = [u for u in _units(skill["body"]) if "`plan_cut`" in u and "ExitPlanMode" in u
            and re.search(r"(say|tell)[^.]{0,60}\b(cut|not whole|incomplete)\b", u, re.I)]
    assert hits, "with ExitPlanMode the skill must say: `plan_cut` -> tell the user that the plan is cut"

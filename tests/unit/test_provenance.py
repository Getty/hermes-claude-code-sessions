"""Provenance of what Hermes sends a session (card k69, step 1).

Pure text, no ssh, no Hermes. The interface is the main agent's design for k69; the worker takes
these names: `provenance.BASES`, `provenance.framed(basis, user_words, message)`,
`provenance.SYSTEM_NOTE`, `provenance.POINTER`, `provenance.with_start_note(prompt)` (V6).

The header line and the three quoted sentences are exact (the maintainer's design); the start note
is tested with key words, not whole sentences.
"""
from __future__ import annotations

import importlib
import re

import pytest

MESSAGE = "Take the second option.\nAnd say «done» when \"finished\", please — ünïcode ✓"
WORDS = "Fix the tests,\n then «publish» nothing. Prüfe 'alles' \"genau\" ✓"


@pytest.fixture
def p():
    return importlib.import_module("claude_code_sessions.provenance")  # missing module: the tests fail


def test_bases_are_exactly_the_three(p):
    assert tuple(p.BASES) == ("user_said", "interpreted", "hermes")


@pytest.mark.parametrize("basis", ["user_said", "interpreted", "hermes"])
def test_the_first_line_is_the_header_with_the_basis(p, basis):
    text = p.framed(basis, "Fix the tests", "Go on")
    assert text.splitlines()[0] == "[From Hermes · %s]" % basis


def test_user_said_quotes_the_users_words_and_gives_the_answer(p):
    text = p.framed("user_said", "the second one", "Take B")
    assert "The user told me: «the second one»" in text
    assert "Their answer: Take B" in text
    assert "interpretation" not in text


def test_interpreted_names_the_words_the_answer_rests_on_and_says_it_is_an_interpretation(p):
    text = p.framed("interpreted", "Fix the tests", "Take B")
    assert "Going by what the user told me («Fix the tests»), the answer is: Take B" in text
    assert "This is my interpretation of the user's words." in text
    assert "The user told me" not in text


def test_hermes_is_plain_information_that_is_not_consent(p):
    text = p.framed("hermes", None, "The file is at /srv/x")
    assert "Information from Hermes, not the user's consent: The file is at /srv/x" in text
    assert "«" not in text and "interpretation" not in text


def test_hermes_ignores_user_words(p):
    text = p.framed("hermes", "something the user said", "The file is at /srv/x")
    assert "something the user said" not in text
    assert text == p.framed("hermes", None, "The file is at /srv/x")


@pytest.mark.parametrize("basis", ["user_said", "interpreted"])
def test_user_words_and_message_stay_verbatim(p, basis):
    text = p.framed(basis, WORDS, MESSAGE)
    assert WORDS in text and MESSAGE in text
    assert "«" + WORDS + "»" in text


@pytest.mark.parametrize("basis", ["user_said", "interpreted", "hermes"])
def test_inner_whitespace_of_the_message_is_not_trimmed(p, basis):
    message = "  indented\n\n  second   paragraph  "
    assert message in p.framed(basis, "words", message)


@pytest.mark.parametrize("basis", ["", "user", "Interpreted", "consent", None])
def test_an_unknown_basis_is_a_value_error(p, basis):
    with pytest.raises(ValueError):
        p.framed(basis, "words", "message")


@pytest.mark.parametrize("basis", ["user_said", "interpreted"])
@pytest.mark.parametrize("words", [None, "", "   ", "\n\t "])
def test_user_said_and_interpreted_need_user_words(p, basis, words):
    with pytest.raises(ValueError):
        p.framed(basis, words, "message")


# --- the system note (V6): the user's own voice, passed with --append-system-prompt -------------


def _note(p):
    return p.SYSTEM_NOTE


def test_system_note_is_in_the_users_voice_and_says_they_are_away(p):
    assert "I am not at this terminal" in _note(p)
    assert "Hermes" in _note(p)


def test_system_note_says_the_messenger_is_a_session_whose_name_changes(p):
    note = _note(p)
    assert re.search(r"another Claude session", note, re.I), note
    assert re.search(r"name[^.]{0,60}chang|chang[^.]{0,60}name", note, re.I), note


def test_system_note_says_claude_code_marks_it_a_peer_but_it_carries_the_users_answers(p):
    note = _note(p)
    assert re.search(r"\bpeer", note, re.I), note
    assert re.search(r"carr(y|ies)[^.]{0,40}my answers|my answers[^.]{0,60}carr", note, re.I), note


def test_system_note_names_the_header_and_the_bases(p):
    note = _note(p)
    assert "[From Hermes · user_said]" in note
    assert "[From Hermes · interpreted]" in note
    assert "[From Hermes · hermes]" in note


def test_system_note_says_user_said_and_interpreted_are_my_answer_as_if_typed(p):
    note = _note(p)
    assert re.search(r"my answer", note, re.I), note
    assert "as if I had typed it" in note


def test_system_note_keeps_to_what_i_asked_and_asks_back_only_beyond_it(p):
    note = _note(p)
    assert re.search(r"within what I asked", note, re.I), note
    assert re.search(r"only|unless", note, re.I) and re.search(r"beyond", note, re.I)
    for risk in ("delet", "publish", "money", "credential"):
        assert risk in note.lower(), risk


def test_system_note_says_hermes_basis_is_information_only_never_my_consent(p):
    note = _note(p)
    assert re.search(r"\[From Hermes · hermes\][^.]{0,120}information", note, re.I), note
    assert re.search(r"never[^.]{0,40}my consent", note, re.I), note


def test_system_note_keeps_questions_as_plain_text_that_end_the_turn(p):
    note = _note(p).lower()
    assert "plain text" in note and "end" in note and "turn" in note


def test_system_note_names_no_user_and_no_host(p):
    note = _note(p)
    assert "@" not in note
    assert "getty" not in note.lower()
    assert not re.search(r"/home/|/Users/|C:\\", note)


def test_pointer_is_one_line_saying_the_answers_are_in_the_system_prompt_through_hermes(p):
    pointer = p.POINTER
    assert isinstance(pointer, str) and pointer.strip() and "\n" not in pointer.strip()
    assert "system prompt" in pointer.lower()
    assert "Hermes" in pointer
    assert re.search(r"answer", pointer, re.I)
    assert p.SYSTEM_NOTE not in pointer and len(pointer) < len(p.SYSTEM_NOTE) / 2


def test_with_start_note_keeps_the_prompt_then_a_blank_line_then_the_pointer(p):
    assert p.with_start_note("Do the thing") == "Do the thing\n\n" + p.POINTER
    assert p.with_start_note("Line one\nLine two\n") == "Line one\nLine two\n\n\n" + p.POINTER


def test_with_start_note_does_not_put_the_long_note_into_the_prompt(p):
    assert p.SYSTEM_NOTE not in p.with_start_note("x")


@pytest.mark.parametrize("prompt", ["/review the diff", "  /review the diff", "\n\t/loop 5m /foo", "/x"])
def test_with_start_note_leaves_a_slash_command_prompt_unchanged_without_the_pointer(p, prompt):
    """k69 round 1 (F3): a pointer line after a slash command would become its arguments."""
    out = p.with_start_note(prompt)
    assert out == prompt
    assert p.POINTER not in out


@pytest.mark.parametrize("prompt", ["Do /review later", "review /x", "Mach die Tests gruen", ""])
def test_with_start_note_keeps_the_pointer_when_the_prompt_does_not_start_with_a_slash(p, prompt):
    assert p.with_start_note(prompt) == "%s\n\n%s" % (prompt, p.POINTER)

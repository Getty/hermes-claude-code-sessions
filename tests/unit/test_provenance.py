"""Provenance of what Hermes sends a session (card k69, step 1).

Pure text, no ssh, no Hermes. The interface is the main agent's design for k69; the worker takes
these names: `provenance.BASES`, `provenance.framed(basis, user_words, message)`,
`provenance.START_NOTE`, `provenance.with_start_note(prompt)`.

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


# --- the note at the end of every start prompt -----------------------------------------------


def test_with_start_note_keeps_the_prompt_then_a_blank_line_then_the_note(p):
    assert p.with_start_note("Do the thing") == "Do the thing\n\n" + p.START_NOTE
    assert p.with_start_note("Line one\nLine two\n") == "Line one\nLine two\n\n\n" + p.START_NOTE


def _note(p):
    return p.START_NOTE


def test_start_note_names_the_header_and_the_three_bases(p):
    note = _note(p)
    assert "[From Hermes · " in note
    for basis in ("user_said", "interpreted", "hermes"):
        assert basis in note


def test_start_note_says_user_said_counts_as_the_users_input(p):
    assert re.search(r"user_said[^.]{0,80}(user.{0,20}(input|answer|word)|input)", _note(p), re.I), _note(p)


def test_start_note_says_to_accept_interpreted_and_ask_back_only_beyond_the_instruction(p):
    note = _note(p)
    assert re.search(r"interpreted[^.]{0,200}accept|accept[^.]{0,200}interpreted", note, re.I), note
    assert re.search(r"quoted", note, re.I), "the quoted instruction is not named"
    assert re.search(r"only|unless|except", note, re.I) and re.search(r"beyond|exceed|outside|goes? further", note, re.I)
    for risk in ("delet", "publish", "money", "credential"):
        assert risk in note.lower(), risk


def test_start_note_says_hermes_is_never_the_users_consent(p):
    assert re.search(r"hermes[^.]{0,80}(never|not)[^.]{0,80}consent", _note(p), re.I), _note(p)


def test_start_note_keeps_questions_as_plain_text_that_end_the_turn(p):
    note = _note(p).lower()
    assert "plain text" in note and "end" in note and "turn" in note

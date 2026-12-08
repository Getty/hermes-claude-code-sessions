"""What Hermes sends a session names its basis (card k69).

The plugin builds the frame from fields; the model never writes it. `user_said`: the user's literal
answer. `interpreted`: Hermes' reading of the user's quoted words (the normal case). `hermes`: plain
information, never the user's consent. The texts reach Claude Code and are English, like the other
texts that reach a session.
"""
from __future__ import annotations

BASES = ("user_said", "interpreted", "hermes")

START_NOTE = (
    "Messages that begin with a line \"[From Hermes · <basis>]\" come from Hermes, which acts for the "
    "user who gave you this task. The basis says what the message rests on: user_said is the user's "
    "own input, word for word; interpreted is Hermes' reading of the user's quoted instruction: accept "
    "it and keep working within that instruction, and ask back only when a step clearly goes beyond it "
    "(deleting, publishing, spending money, credentials); hermes is plain information from Hermes and "
    "never the user's consent. Ask any question as plain text in your reply and end your turn; the "
    "answer arrives as such a message."
)


def framed(basis: str, user_words: str | None, message: str) -> str:
    """`message` under the header `[From Hermes · <basis>]`; `user_words` and `message` verbatim.
    ValueError on an unknown basis, or on user_said/interpreted without `user_words`."""
    if basis not in BASES:
        raise ValueError("basis %r is none of %s" % (basis, list(BASES)))
    header = "[From Hermes · %s]" % basis
    if basis == "hermes":
        return "%s\nInformation from Hermes, not the user's consent: %s" % (header, message)
    if not isinstance(user_words, str) or not user_words.strip():
        raise ValueError("basis %s needs the user's words" % basis)
    if basis == "user_said":
        return "%s\nThe user told me: «%s»\nTheir answer: %s" % (header, user_words, message)
    return ("%s\nGoing by what the user told me («%s»), the answer is: %s\nThis is my interpretation of "
            "the user's words." % (header, user_words, message))


def with_start_note(prompt: str) -> str:
    """The start prompt for Claude Code: the user's prompt, a blank line, then `START_NOTE`."""
    return "%s\n\n%s" % (prompt, START_NOTE)

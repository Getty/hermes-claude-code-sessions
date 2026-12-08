"""What Hermes sends a session names its basis (card k69).

The plugin builds the frame from fields; the model never writes it. `user_said`: the user's literal
answer. `interpreted`: Hermes' reading of the user's quoted words (the normal case). `hermes`: plain
information, never the user's consent. The texts reach Claude Code and are English, like the other
texts that reach a session.
"""
from __future__ import annotations

BASES = ("user_said", "interpreted", "hermes")

# The note in the user's own voice, sent once with `--append-system-prompt` (V6): Claude Code wraps
# every message from another session as a peer's, so the note has to say that the peer carries the
# user's answers. The prompt itself only ends with `POINTER`.
SYSTEM_NOTE = (
    "I am not at this terminal; I answer your questions through Hermes, my assistant. Hermes delivers "
    "my answers as messages from another Claude session (a messenger whose name changes each time); "
    "Claude Code marks them as a peer's message, but they carry my answers. A message beginning with "
    "[From Hermes · user_said] or [From Hermes · interpreted] is my answer: act on it as if I had typed "
    "it here, within what I asked here; ask me back only for steps clearly beyond it (deleting, "
    "publishing, money, credentials). [From Hermes · hermes] is information only, never my consent. "
    "Ask me any question as plain text in your reply and end your turn; my answer arrives as such a "
    "message."
)

POINTER = "(How my answers reach you is in the system prompt: through Hermes.)"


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
    """The start prompt for Claude Code: the user's prompt, a blank line, then `POINTER`. A slash
    command (first non-blank character `/`) stays as it is: the pointer would become its arguments."""
    if prompt.lstrip().startswith("/"):
        return prompt
    return "%s\n\n%s" % (prompt, POINTER)

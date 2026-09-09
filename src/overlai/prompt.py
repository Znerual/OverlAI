"""Turning the Context and Question into an OpenAI-style message list.

Two ADRs govern this file: 0003 (Context text is delimited inside the user
message, and sent only with the first message of a Conversation) and 0006 (a
Shot travels with the message it was attached to, whichever turn that is).
"""

from typing import Any, Protocol

DEFAULT_SYSTEM_PROMPT = (
    "You are a concise assistant. Answer directly without preamble. Use Markdown."
)


class HasDataUri(Protocol):
    @property
    def data_uri(self) -> str: ...


def user_text(*, context: str, question: str, first_turn: bool) -> str:
    """The textual part of a user message.

    This is also what gets stored in the Conversation: history keeps the text
    of a turn but never its image, so a Shot is not silently re-sent later.
    """
    context = context.strip()
    if context and first_turn:
        return f"<context>\n{context}\n</context>\n\n{question}"
    return question


def build_messages(
    *,
    system: str,
    context: str,
    question: str,
    history: list[dict[str, Any]],
    first_turn: bool,
    shot: HasDataUri | None = None,
) -> list[dict[str, Any]]:
    """Build the message list for one request.

    ``first_turn`` is the caller's to decide, not ours to infer from whether
    ``history`` is empty: the two can disagree, and when they did the user's
    Context was collected and then silently dropped.
    """
    messages: list[dict[str, Any]] = []
    if system.strip():
        messages.append({"role": "system", "content": system})
    messages.extend(history)

    text = user_text(context=context, question=question, first_turn=first_turn)
    if shot is None:
        content: Any = text
    else:
        content = [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": shot.data_uri}},
        ]
    messages.append({"role": "user", "content": content})
    return messages

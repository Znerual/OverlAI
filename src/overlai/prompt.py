"""Turning the Context and Question into an OpenAI-style message list.

Four ADRs govern this file: 0003 (Context text is delimited inside the user
message, and sent only with the first message of a Conversation), 0006 (a Shot
travels with the message it was attached to, whichever turn that is), 0010
(a Transcript is a third modality of Context, and follows 0003's rule rather
than 0006's - it is text, and re-sending minutes of it every turn would fill
the window) and 0013 (a Document travels with its own message, like a Shot,
but as text it stays in the history afterwards).
"""

from collections.abc import Sequence
from typing import Any, Protocol

DEFAULT_SYSTEM_PROMPT = (
    "You are a concise assistant. Answer directly without preamble. Use Markdown."
)


class HasDataUri(Protocol):
    @property
    def data_uri(self) -> str: ...


class HasNameAndText(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def text(self) -> str: ...


def _document_block(document: HasNameAndText) -> str:
    # The name is an attribute so a Question can say "compare a.pdf with b.pdf".
    name = document.name.replace("&", "&amp;").replace('"', "&quot;")
    return f'<document name="{name}">\n{document.text.strip()}\n</document>'


def user_text(
    *,
    context: str,
    question: str,
    first_turn: bool,
    transcript: str = "",
    documents: Sequence[HasNameAndText] = (),
) -> str:
    """The textual part of a user message.

    This is also what gets stored in the Conversation: history keeps the text
    of a turn but never its image, so a Shot is not silently re-sent later.

    Context text and a Transcript are kept in separate blocks rather than
    concatenated. They are quoted from different places - one read, one heard -
    and a model told which is which can be asked to compare them.

    Documents go in whatever the turn: each is sent with the message it was
    added to, and is kept in history from then on like any other text.
    """
    blocks = []
    if first_turn:
        context = context.strip()
        transcript = transcript.strip()
        if context:
            blocks.append(f"<context>\n{context}\n</context>")
        if transcript:
            blocks.append(f"<transcript>\n{transcript}\n</transcript>")
    blocks.extend(_document_block(document) for document in documents)
    return "\n\n".join([*blocks, question])


def build_messages(
    *,
    system: str,
    context: str,
    question: str,
    history: list[dict[str, Any]],
    first_turn: bool,
    shot: HasDataUri | None = None,
    transcript: str = "",
    documents: Sequence[HasNameAndText] = (),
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

    text = user_text(
        context=context,
        question=question,
        first_turn=first_turn,
        transcript=transcript,
        documents=documents,
    )
    if shot is None:
        content: Any = text
    else:
        content = [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": shot.data_uri}},
        ]
    messages.append({"role": "user", "content": content})
    return messages

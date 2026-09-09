"""Turning the two text fields into an OpenAI-style message list.

See docs/adr/0003-context-sent-as-delimited-user-content.md for why Context is
delimited inside the user message rather than placed in the system slot.
"""

DEFAULT_SYSTEM_PROMPT = (
    "You are a concise assistant. Answer directly without preamble. Use Markdown."
)


def build_messages(
    *,
    system: str,
    context: str,
    question: str,
    history: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Build the message list for one request.

    ``history`` is the Conversation so far. Context is included only when the
    history is empty, so a follow-up carries the pasted material exactly once.
    """
    messages: list[dict[str, str]] = []
    if system.strip():
        messages.append({"role": "system", "content": system})
    messages.extend(history)

    context = context.strip()
    if context and not history:
        content = f"<context>\n{context}\n</context>\n\n{question}"
    else:
        content = question
    messages.append({"role": "user", "content": content})
    return messages

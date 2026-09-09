"""The Conversation: one Show/Close cycle's worth of messages.

Never persisted, never resumed. A hidden Conversation left untouched past the
idle timeout is Stale and gets Cleared on the next Show.
"""


class Conversation:
    def __init__(self) -> None:
        self.messages: list[dict[str, str]] = []
        self._last_activity = 0.0

    @property
    def is_empty(self) -> bool:
        return not self.messages

    @property
    def is_first_turn(self) -> bool:
        """True while no Question has been asked, so Context is still owed."""
        return not any(message["role"] == "user" for message in self.messages)

    def add_user(self, content: str, *, now: float) -> None:
        self.messages.append({"role": "user", "content": content})
        self._last_activity = now

    def add_assistant(self, content: str, *, now: float) -> None:
        self.messages.append({"role": "assistant", "content": content})
        self._last_activity = now

    def discard_last_user(self) -> str | None:
        """Drop a trailing user message, returning its content.

        A request that failed leaves a Question nobody answered; keeping it
        would send two consecutive user turns on the next attempt and drag the
        unanswered one along for the rest of the Conversation.
        """
        if self.messages and self.messages[-1]["role"] == "user":
            return self.messages.pop()["content"]
        return None

    def touch(self, *, now: float) -> None:
        self._last_activity = now

    def clear(self) -> None:
        self.messages = []
        self._last_activity = 0.0

    def is_stale(self, *, now: float, idle_timeout: float) -> bool:
        if self.is_empty:
            return False
        return now - self._last_activity > idle_timeout

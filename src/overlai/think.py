"""Stripping Thinking out of a streaming Reply.

Thinking is suppressed at the request level, but not every model honours that,
so the stream is filtered defensively too. Tags can straddle chunk boundaries,
hence the buffered state machine rather than a regex.
"""

OPEN = "<think>"
CLOSE = "</think>"


def _partial_tag_length(text: str, tag: str) -> int:
    """Length of the longest suffix of ``text`` that starts ``tag``."""
    for length in range(min(len(text), len(tag) - 1), 0, -1):
        if tag.startswith(text[-length:]):
            return length
    return 0


class ThinkStripper:
    def __init__(self) -> None:
        self._buffer = ""
        self._inside = False
        self._trim_leading = False

    def feed(self, chunk: str) -> str:
        """Consume a stream chunk, returning the text safe to display now."""
        self._buffer += chunk
        emitted: list[str] = []

        while True:
            if self._inside:
                index = self._buffer.find(CLOSE)
                if index >= 0:
                    self._buffer = self._buffer[index + len(CLOSE) :]
                    self._inside = False
                    self._trim_leading = True
                    continue
                # Discard the block's content, but hold back anything that
                # might turn out to be the start of the closing tag.
                keep = _partial_tag_length(self._buffer, CLOSE)
                self._buffer = self._buffer[len(self._buffer) - keep :] if keep else ""
                break

            index = self._buffer.find(OPEN)
            if index >= 0:
                emitted.append(self._buffer[:index])
                self._buffer = self._buffer[index + len(OPEN) :]
                self._inside = True
                continue
            keep = _partial_tag_length(self._buffer, OPEN)
            split = len(self._buffer) - keep
            emitted.append(self._buffer[:split])
            self._buffer = self._buffer[split:]
            break

        return self._clean("".join(emitted))

    def flush(self) -> str:
        """Emit whatever is left once the stream ends."""
        if self._inside:
            # An unclosed block: everything buffered was Thinking.
            self._buffer = ""
            return ""
        remainder, self._buffer = self._buffer, ""
        return self._clean(remainder)

    def _clean(self, text: str) -> str:
        if not self._trim_leading:
            return text
        stripped = text.lstrip()
        if stripped:
            self._trim_leading = False
        return stripped

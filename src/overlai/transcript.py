"""The Transcript: the spoken half of Context.

Held as Turns rather than as text, for one reason: naming an unresolved Speaker
means telling AudioAgent which voice print to rename, and that id travels per
Turn. Flattening to a string early would throw it away and reduce Q11's
permanent naming to a per-Transcript relabel.

Rendered to text only when a request is built. See
docs/adr/0010-transcripts-come-from-audioagent.md.
"""

from dataclasses import dataclass
from datetime import datetime

UNKNOWN = "Unknown"
MINTED_PREFIX = "SPEAKER_"

MIC = "mic"
SYS = "sys"

# What each Role is called in a Turn whose Speaker is unresolved. A name is
# more use than a side, so the side only appears when there is no name.
ROLE_LABELS = {MIC: "me", SYS: "system"}


@dataclass(frozen=True)
class Turn:
    """One stretch of speech: who, what, when, and which side it came from."""

    speaker: str
    text: str
    timestamp: float
    role: str | None = None
    centroid_id: str | None = None
    entry_id: str | None = None

    @property
    def is_resolved(self) -> bool:
        """Whether AudioAgent put a name to this voice.

        ``Unknown`` is a real stored name, not a null, and ``SPEAKER_03`` is a
        minted label for a voice heard consistently but never named. Neither is
        a person, and both are worth offering to name.
        """
        return self.speaker != UNKNOWN and not self.speaker.startswith(MINTED_PREFIX)

    @property
    def can_be_named(self) -> bool:
        """Naming needs a voice print to attach the name to."""
        return not self.is_resolved and bool(self.centroid_id)

    @property
    def clock(self) -> str:
        return datetime.fromtimestamp(self.timestamp).strftime("%H:%M:%S")

    @property
    def label(self) -> str:
        """The Speaker as shown, with the Role only where there is no name."""
        if self.is_resolved:
            return self.speaker
        side = ROLE_LABELS.get(self.role or "")
        return f"{side}/{self.speaker}" if side else self.speaker

    def as_line(self) -> str:
        return f"[{self.clock}] {self.label}: {self.text}"


@dataclass(frozen=True)
class Transcript:
    turns: tuple[Turn, ...] = ()
    session_id: str | None = None
    capped: bool = False
    preroll_seconds: float = 0.0

    @classmethod
    def from_payload(cls, payload: dict) -> "Transcript":
        turns = [
            Turn(
                speaker=entry.get("speaker") or UNKNOWN,
                text=(entry.get("text") or "").strip(),
                timestamp=float(entry.get("timestamp") or 0.0),
                role=entry.get("role"),
                centroid_id=entry.get("embedding_id"),
                entry_id=entry.get("id"),
            )
            for entry in payload.get("turns") or []
        ]
        turns = [turn for turn in turns if turn.text]
        # Each Role is transcribed separately, so the order they arrive in is
        # not the order they were spoken in.
        turns.sort(key=lambda turn: turn.timestamp)
        return cls(
            turns=tuple(turns),
            session_id=payload.get("session_id"),
            capped=bool(payload.get("capped")),
            preroll_seconds=float(payload.get("preroll_seconds") or 0.0),
        )

    @property
    def is_empty(self) -> bool:
        return not self.turns

    def as_text(self) -> str:
        """The form a Question is asked about."""
        return "\n".join(turn.as_line() for turn in self.turns)

    @property
    def unnamed(self) -> tuple[str, ...]:
        """Speaker labels that could be named, each listed once."""
        seen = {}
        for turn in self.turns:
            if turn.can_be_named:
                seen.setdefault(turn.speaker, turn.centroid_id)
        return tuple(seen)

    def centroid_for(self, speaker: str) -> str | None:
        for turn in self.turns:
            if turn.speaker == speaker and turn.centroid_id:
                return turn.centroid_id
        return None

    def renamed(self, centroid_id: str, name: str) -> "Transcript":
        """A copy with every Turn of one voice print renamed.

        Matched on the voice print, never on the label shown. AudioAgent
        renames one voice print and nothing else, so relabelling by name would
        claim turns the server left alone - and since a Transcript is what the
        Question is asked about, it would tell the Model that a second
        person's words were spoken by the first.
        """
        turns = tuple(
            Turn(
                speaker=name,
                text=turn.text,
                timestamp=turn.timestamp,
                role=turn.role,
                centroid_id=turn.centroid_id,
                entry_id=turn.entry_id,
            )
            if turn.centroid_id == centroid_id
            else turn
            for turn in self.turns
        )
        return Transcript(
            turns=turns,
            session_id=self.session_id,
            capped=self.capped,
            preroll_seconds=self.preroll_seconds,
        )

    def label(self) -> str:
        """A one-line description for the Overlay's attachment row."""
        if self.is_empty:
            return "No speech"
        speakers = len({turn.speaker for turn in self.turns})
        span = self.turns[-1].timestamp - self.turns[0].timestamp
        parts = [f"{len(self.turns)} turns", f"{speakers} speakers", f"{span:.0f}s"]
        if self.capped:
            parts.append("length cap reached")
        return ", ".join(parts)

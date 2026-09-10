"""The Transcript: attributed speech, as OverlAI holds and renders it."""

from overlai.transcript import Transcript, Turn

# 2026-09-10 14:03:11 UTC, and two seconds later.
FIRST = 1789048991.0
SECOND = FIRST + 4.0


def payload(*turns, session_id="s1", capped=False, preroll=30.0):
    return {
        "status": "ok",
        "session_id": session_id,
        "capped": capped,
        "preroll_seconds": preroll,
        "turns": list(turns),
    }


def entry(speaker, text, timestamp, role="sys", embedding_id="c1", id="e1"):
    return {
        "id": id,
        "speaker": speaker,
        "text": text,
        "timestamp": timestamp,
        "role": role,
        "embedding_id": embedding_id,
    }


def test_a_transcript_is_read_from_what_audioagent_returned():
    transcript = Transcript.from_payload(
        payload(
            entry("Laurenz", "where were we", FIRST, role="mic"),
            entry("Bob", "the budget", SECOND),
        )
    )

    assert [t.speaker for t in transcript.turns] == ["Laurenz", "Bob"]
    assert [t.role for t in transcript.turns] == ["mic", "sys"]
    assert transcript.session_id == "s1"
    assert not transcript.is_empty


def test_turns_are_ordered_by_when_they_were_said():
    transcript = Transcript.from_payload(
        payload(entry("Bob", "second", SECOND), entry("Me", "first", FIRST))
    )

    assert [t.text for t in transcript.turns] == ["first", "second"]


def test_a_payload_with_no_turns_is_an_empty_transcript():
    assert Transcript.from_payload(payload()).is_empty


def test_a_named_speaker_is_resolved():
    assert Turn("Laurenz", "hi", FIRST).is_resolved


def test_unknown_and_minted_labels_are_not_resolved():
    assert not Turn("Unknown", "hi", FIRST).is_resolved
    assert not Turn("SPEAKER_03", "hi", FIRST).is_resolved


def test_the_rendered_text_names_the_speaker_and_the_time():
    transcript = Transcript.from_payload(
        payload(entry("Laurenz", "where were we", FIRST, role="mic"))
    )
    line = transcript.as_text()

    assert line.endswith("] Laurenz: where were we")
    assert line.startswith("[")


def test_an_unresolved_speaker_is_rendered_with_the_side_it_came_from():
    transcript = Transcript.from_payload(
        payload(
            entry("SPEAKER_03", "who am i", FIRST, role="sys"),
            entry("Unknown", "and me", SECOND, role="mic"),
        )
    )

    assert "system/SPEAKER_03: who am i" in transcript.as_text()
    assert "me/Unknown: and me" in transcript.as_text()


def test_turns_with_no_text_are_dropped():
    transcript = Transcript.from_payload(
        payload(entry("Bob", "   ", FIRST), entry("Bob", "real", SECOND))
    )

    assert [t.text for t in transcript.turns] == ["real"]


def test_only_unresolved_speakers_with_a_voice_print_can_be_named():
    transcript = Transcript.from_payload(
        payload(
            entry("Laurenz", "named already", FIRST, embedding_id="c1"),
            entry("SPEAKER_03", "nameable", SECOND, embedding_id="c2"),
            entry("Unknown", "no voice print", SECOND + 1, embedding_id=None),
        )
    )

    assert transcript.unnamed == ("SPEAKER_03",)
    assert transcript.centroid_for("SPEAKER_03") == "c2"


def test_each_nameable_speaker_is_offered_once():
    transcript = Transcript.from_payload(
        payload(
            entry("SPEAKER_03", "one", FIRST, embedding_id="c2"),
            entry("SPEAKER_03", "two", SECOND, embedding_id="c2"),
        )
    )

    assert transcript.unnamed == ("SPEAKER_03",)


def test_renaming_a_speaker_relabels_only_that_speakers_turns():
    transcript = Transcript.from_payload(
        payload(
            entry("SPEAKER_03", "one", FIRST, embedding_id="c2"),
            entry("Bob", "two", SECOND, embedding_id="c1"),
        )
    )

    renamed = transcript.renamed("c2", "Alice")

    assert [t.speaker for t in renamed.turns] == ["Alice", "Bob"]
    assert renamed.session_id == transcript.session_id
    # The original is untouched: a failed rename must not have relabelled it.
    assert [t.speaker for t in transcript.turns] == ["SPEAKER_03", "Bob"]


def test_the_label_says_what_was_captured():
    transcript = Transcript.from_payload(
        payload(entry("Me", "one", FIRST), entry("Bob", "two", FIRST + 12.0))
    )

    assert transcript.label() == "2 turns, 2 speakers, 12s"


def test_the_label_says_when_the_length_cap_was_hit():
    transcript = Transcript.from_payload(
        payload(entry("Me", "one", FIRST), capped=True)
    )

    assert "length cap reached" in transcript.label()


def test_renaming_follows_the_voice_print_not_the_label():
    """Two voices can share a label; only one of them is being named.

    Matching on the label would relabel turns the server did not rename, and
    then tell the model a second person's words were spoken by the first.
    """
    transcript = Transcript.from_payload(
        payload(
            entry("SPEAKER_03", "first voice", FIRST, embedding_id="c2", id="e1"),
            entry("SPEAKER_03", "other voice", SECOND, embedding_id="c9", id="e2"),
        )
    )

    renamed = transcript.renamed("c2", "Alice")

    assert [t.speaker for t in renamed.turns] == ["Alice", "SPEAKER_03"]


def test_naming_needs_the_turn_that_was_clicked():
    transcript = Transcript.from_payload(
        payload(
            entry("SPEAKER_03", "one", FIRST, embedding_id="c2", id="e1"),
            entry("SPEAKER_04", "two", SECOND, embedding_id="c9", id="e2"),
        )
    )

    assert [t.entry_id for t in transcript.turns if t.can_be_named] == ["e1", "e2"]

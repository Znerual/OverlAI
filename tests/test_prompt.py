from overlai.prompt import DEFAULT_SYSTEM_PROMPT, build_messages, user_text


def build(**kwargs):
    defaults = {
        "system": "sys",
        "context": "",
        "question": "q",
        "history": [],
        "first_turn": True,
    }
    return build_messages(**{**defaults, **kwargs})


def test_question_only_when_no_context():
    assert build(question="what is 2+2?") == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "what is 2+2?"},
    ]


def test_context_is_wrapped_in_delimiters_before_the_question():
    msgs = build(context="Dear sir,\nregards", question="summarise")
    assert msgs[1]["content"] == (
        "<context>\nDear sir,\nregards\n</context>\n\nsummarise"
    )


def test_context_is_sent_only_with_the_first_message_of_a_conversation():
    history = [
        {"role": "user", "content": "<context>\nfoo\n</context>\n\nfirst"},
        {"role": "assistant", "content": "answer"},
    ]
    msgs = build(context="foo", question="follow up", history=history, first_turn=False)
    assert msgs[-1] == {"role": "user", "content": "follow up"}
    assert msgs[1:3] == history


def test_context_whitespace_only_is_treated_as_absent():
    assert build(context="  \n\t ")[1]["content"] == "q"


def test_empty_system_prompt_is_omitted_entirely():
    assert build(system="") == [{"role": "user", "content": "q"}]


def test_default_system_prompt_asks_for_concision_and_markdown():
    assert "concise" in DEFAULT_SYSTEM_PROMPT.lower()
    assert "markdown" in DEFAULT_SYSTEM_PROMPT.lower()


def test_first_turn_is_the_callers_decision_not_inferred_from_history():
    # These two diverged before: ask() asked the Conversation whether this was
    # the first turn while build_messages asked whether history was empty. A
    # history holding only an assistant message made them disagree, and the
    # user's Context was collected and then silently dropped.
    history = [{"role": "assistant", "content": "orphan reply"}]
    msgs = build(context="important background", history=history, first_turn=True)
    assert "important background" in msgs[-1]["content"]


class FakeShot:
    data_uri = "data:image/png;base64,AAAA"


def test_a_shot_makes_the_user_message_a_content_array():
    msgs = build(question="what is this?", shot=FakeShot())
    assert msgs[-1]["content"] == [
        {"type": "text", "text": "what is this?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]


def test_context_text_and_a_shot_are_both_sent():
    msgs = build(
        context="config.toml contents", question="why does it fail?", shot=FakeShot()
    )
    assert msgs[-1]["content"][0]["text"] == (
        "<context>\nconfig.toml contents\n</context>\n\nwhy does it fail?"
    )
    assert msgs[-1]["content"][1]["type"] == "image_url"


def test_a_shot_attached_at_a_later_turn_still_travels_with_its_message():
    # ADR-0006: unlike Context text, a Shot is not first-turn-only.
    history = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "answer"},
    ]
    msgs = build(
        question="and this?", history=history, first_turn=False, shot=FakeShot()
    )
    assert msgs[-1]["content"][1]["image_url"]["url"].startswith("data:image/png")


def test_the_text_stored_in_history_carries_no_image():
    assert user_text(context="ctx", question="q", first_turn=True) == (
        "<context>\nctx\n</context>\n\nq"
    )
    assert user_text(context="ctx", question="q", first_turn=False) == "q"


# ---------- the Transcript ----------

TRANSCRIPT = "[14:03:11] Laurenz: where were we\n[14:03:15] Bob: the budget"


def test_a_transcript_is_wrapped_in_its_own_delimiters():
    msgs = build(transcript=TRANSCRIPT, question="what did Bob want?")
    assert msgs[1]["content"] == (
        f"<transcript>\n{TRANSCRIPT}\n</transcript>\n\nwhat did Bob want?"
    )


def test_context_text_and_a_transcript_are_both_sent_and_stay_distinct():
    msgs = build(context="the agenda", transcript=TRANSCRIPT, question="compare")
    assert msgs[1]["content"] == (
        "<context>\nthe agenda\n</context>\n\n"
        f"<transcript>\n{TRANSCRIPT}\n</transcript>\n\n"
        "compare"
    )


def test_a_transcript_is_sent_only_with_the_first_message_of_a_conversation():
    msgs = build(transcript=TRANSCRIPT, question="and then?", first_turn=False)
    assert msgs[1]["content"] == "and then?"


def test_a_transcript_travels_alongside_a_shot():
    class FakeShot:
        data_uri = "data:image/png;base64,AAA"

    msgs = build(transcript=TRANSCRIPT, question="both", shot=FakeShot())
    content = msgs[1]["content"]
    assert content[0]["type"] == "text"
    assert "<transcript>" in content[0]["text"]
    assert content[1]["image_url"]["url"] == "data:image/png;base64,AAA"


def test_an_empty_transcript_adds_nothing():
    assert build(transcript="   ", question="q")[1]["content"] == "q"


class Doc:
    def __init__(self, name: str, text: str):
        self.name = name
        self.text = text


def test_a_document_is_delimited_and_named():
    msgs = build(documents=[Doc("a.pdf", "  page one  ")], question="summarise")
    assert msgs[-1]["content"] == (
        '<document name="a.pdf">\npage one\n</document>\n\nsummarise'
    )


def test_a_document_goes_with_a_later_turn_too():
    msgs = build(
        context="ignored now",
        documents=[Doc("b.txt", "body")],
        first_turn=False,
        question="and this?",
    )
    assert msgs[-1]["content"] == (
        '<document name="b.txt">\nbody\n</document>\n\nand this?'
    )


def test_documents_follow_context_and_transcript_in_order():
    text = user_text(
        context="ctx",
        transcript="said",
        question="q",
        first_turn=True,
        documents=[Doc("one", "1"), Doc("two", "2")],
    )
    assert text.index("<context>") < text.index("<transcript>")
    assert text.index("<transcript>") < text.index('name="one"')
    assert text.index('name="one"') < text.index('name="two"')


def test_a_quote_in_a_document_name_cannot_close_the_attribute():
    text = user_text(
        context="",
        question="q",
        first_turn=True,
        documents=[Doc('x" evil="1', "t")],
    )
    assert '<document name="x&quot; evil=&quot;1">' in text

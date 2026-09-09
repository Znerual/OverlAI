from overlai.prompt import DEFAULT_SYSTEM_PROMPT, build_messages


def test_question_only_when_no_context():
    msgs = build_messages(system="sys", context="", question="what is 2+2?", history=[])
    assert msgs == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "what is 2+2?"},
    ]


def test_context_is_wrapped_in_delimiters_before_the_question():
    msgs = build_messages(
        system="sys", context="Dear sir,\nregards", question="summarise", history=[]
    )
    assert msgs[1]["content"] == (
        "<context>\nDear sir,\nregards\n</context>\n\nsummarise"
    )


def test_context_is_sent_only_with_the_first_message_of_a_conversation():
    history = [
        {"role": "user", "content": "<context>\nfoo\n</context>\n\nfirst"},
        {"role": "assistant", "content": "answer"},
    ]
    msgs = build_messages(
        system="sys", context="foo", question="follow up", history=history
    )
    assert msgs[-1] == {"role": "user", "content": "follow up"}
    assert msgs[1:3] == history


def test_context_whitespace_only_is_treated_as_absent():
    msgs = build_messages(system="sys", context="  \n\t ", question="q", history=[])
    assert msgs[1]["content"] == "q"


def test_empty_system_prompt_is_omitted_entirely():
    msgs = build_messages(system="", context="", question="q", history=[])
    assert msgs == [{"role": "user", "content": "q"}]


def test_default_system_prompt_asks_for_concision_and_markdown():
    assert "concise" in DEFAULT_SYSTEM_PROMPT.lower()
    assert "markdown" in DEFAULT_SYSTEM_PROMPT.lower()

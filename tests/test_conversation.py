from overlai.conversation import Conversation


def test_a_new_conversation_is_empty():
    assert Conversation().messages == []
    assert Conversation().is_empty


def test_turns_accumulate_in_order():
    convo = Conversation()
    convo.add_user("q1", now=0.0)
    convo.add_assistant("a1", now=1.0)
    convo.add_user("q2", now=2.0)
    assert [m["role"] for m in convo.messages] == ["user", "assistant", "user"]
    assert convo.messages[2]["content"] == "q2"


def test_the_first_turn_is_recognised_only_before_any_user_message():
    convo = Conversation()
    assert convo.is_first_turn
    convo.add_user("q1", now=0.0)
    assert not convo.is_first_turn


def test_clearing_empties_the_conversation():
    convo = Conversation()
    convo.add_user("q", now=0.0)
    convo.clear()
    assert convo.is_empty
    assert convo.is_first_turn


def test_a_conversation_goes_stale_once_the_idle_timeout_elapses():
    convo = Conversation()
    convo.add_assistant("a", now=100.0)
    assert not convo.is_stale(now=100.0 + 1799, idle_timeout=1800)
    assert convo.is_stale(now=100.0 + 1801, idle_timeout=1800)


def test_activity_resets_the_staleness_clock():
    convo = Conversation()
    convo.add_assistant("a", now=0.0)
    convo.touch(now=1000.0)
    assert not convo.is_stale(now=1000.0 + 1799, idle_timeout=1800)


def test_an_empty_conversation_is_never_stale():
    assert not Conversation().is_stale(now=1e9, idle_timeout=1800)


def test_an_unanswered_user_turn_can_be_discarded():
    convo = Conversation()
    convo.add_user("q1", now=0.0)
    convo.add_assistant("a1", now=1.0)
    convo.add_user("q2", now=2.0)
    assert convo.discard_last_user() == "q2"
    assert [m["content"] for m in convo.messages] == ["q1", "a1"]


def test_discarding_does_nothing_when_the_last_turn_was_answered():
    convo = Conversation()
    convo.add_user("q1", now=0.0)
    convo.add_assistant("a1", now=1.0)
    assert convo.discard_last_user() is None
    assert len(convo.messages) == 2


def test_discarding_from_an_empty_conversation_is_harmless():
    assert Conversation().discard_last_user() is None

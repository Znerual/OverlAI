from overlai.think import ThinkStripper


def feed(chunks):
    stripper = ThinkStripper()
    return "".join(stripper.feed(chunk) for chunk in chunks) + stripper.flush()


def test_text_without_thinking_passes_through_untouched():
    assert feed(["hello ", "world"]) == "hello world"


def test_a_think_block_is_removed():
    assert feed(["<think>musing</think>answer"]) == "answer"


def test_a_think_block_split_across_chunks_is_removed():
    assert feed(["<thi", "nk>mus", "ing</thi", "nk>ans", "wer"]) == "answer"


def test_text_before_a_think_block_is_kept():
    assert feed(["before<think>x</think>after"]) == "beforeafter"


def test_an_unclosed_think_block_swallows_the_rest():
    assert feed(["<think>never ends"]) == ""


def test_a_partial_tag_at_the_end_of_the_stream_is_emitted_on_flush():
    assert feed(["done<th"]) == "done<th"


def test_a_lone_less_than_is_not_mistaken_for_a_tag():
    assert feed(["a < b and c<d"]) == "a < b and c<d"


def test_leading_whitespace_after_a_think_block_is_trimmed():
    assert feed(["<think>x</think>\n\n  answer"]) == "answer"

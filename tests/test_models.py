from overlai.models import group_models

RESPONSE = {
    "data": [
        {"id": "qwen3.8-27b@q4_k_s"},
        {"id": "qwen3.8-27b@q6_k_xl"},
        {"id": "qwen3.8-27b@q4_k_xl"},
        {"id": "gemma-4-31b-it"},
        {"id": "nvidia/nemotron-3-nano-4b"},
        {"id": "text-embedding-qwen3-embedding-8b@q8_0"},
        {"id": "text-embedding-nomic-embed-text-v1.5"},
    ]
}


def test_quant_suffix_is_split_from_the_base_model():
    assert group_models(RESPONSE)["qwen3.8-27b"] == ["q4_k_s", "q4_k_xl", "q6_k_xl"]


def test_model_without_a_quant_has_an_empty_quant_list():
    assert group_models(RESPONSE)["gemma-4-31b-it"] == []


def test_embedding_models_are_filtered_out():
    grouped = group_models(RESPONSE)
    assert not [name for name in grouped if "embedding" in name]


def test_slashes_in_a_model_id_are_preserved():
    assert "nvidia/nemotron-3-nano-4b" in group_models(RESPONSE)


def test_models_are_ordered_alphabetically():
    assert list(group_models(RESPONSE)) == sorted(group_models(RESPONSE))


def test_missing_or_empty_data_yields_nothing():
    assert group_models({}) == {}
    assert group_models({"data": []}) == {}

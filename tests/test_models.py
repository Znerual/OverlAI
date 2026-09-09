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


V0_RESPONSE = {
    "data": [
        {"id": "qwen3.8-27b@q6_k_xl", "type": "vlm", "state": "loaded"},
        {"id": "qwen3.8-27b@q4_k_s", "type": "vlm", "state": "not-loaded"},
        {"id": "gpt-oss-20b", "type": "llm", "state": "not-loaded"},
        {"id": "gemma-4-31b-it", "type": "vlm", "state": "not-loaded"},
        {"id": "text-embedding-nomic-embed-text-v1.5", "type": "embeddings"},
    ]
}


def test_a_vlm_is_marked_as_a_vision_model():
    from overlai.models import catalog_from_v0

    assert catalog_from_v0(V0_RESPONSE)["qwen3.8-27b"].vision is True
    assert catalog_from_v0(V0_RESPONSE)["gpt-oss-20b"].vision is False


def test_embeddings_are_filtered_by_type_not_by_name():
    from overlai.models import catalog_from_v0

    catalog = catalog_from_v0(
        {"data": [{"id": "some-retriever", "type": "embeddings", "state": "loaded"}]}
    )
    assert catalog == {}


def test_which_quants_are_resident_is_recorded():
    from overlai.models import catalog_from_v0

    entry = catalog_from_v0(V0_RESPONSE)["qwen3.8-27b"]
    assert entry.quants == ["q4_k_s", "q6_k_xl"]
    assert entry.loaded == frozenset({"q6_k_xl"})


def test_a_quantless_model_records_residency_under_the_empty_quant():
    from overlai.models import catalog_from_v0

    entry = catalog_from_v0(
        {"data": [{"id": "gemma-4-31b-it", "type": "vlm", "state": "loaded"}]}
    )["gemma-4-31b-it"]
    assert entry.quants == []
    assert entry.is_loaded("")


def test_the_v1_fallback_leaves_vision_unknown_rather_than_guessing():
    from overlai.models import catalog_from_v1

    entry = catalog_from_v1(RESPONSE)["qwen3.8-27b"]
    assert entry.vision is None
    assert entry.loaded == frozenset()
    assert entry.quants == ["q4_k_s", "q4_k_xl", "q6_k_xl"]


def test_the_v1_fallback_still_filters_embeddings_by_name():
    from overlai.models import catalog_from_v1

    assert not [n for n in catalog_from_v1(RESPONSE) if "embedding" in n]

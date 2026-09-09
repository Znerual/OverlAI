"""Reading the server's model list into Models and their Quants."""


def group_models(response: dict) -> dict[str, list[str]]:
    """Group a ``GET /v1/models`` payload by base Model, listing its Quants.

    Embedding models are dropped: they cannot answer a Question, so offering
    them would only produce a request that fails.
    """
    grouped: dict[str, list[str]] = {}
    for entry in response.get("data") or []:
        model_id = entry.get("id", "")
        if not model_id or "embedding" in model_id:
            continue
        base, _, quant = model_id.partition("@")
        quants = grouped.setdefault(base, [])
        if quant:
            quants.append(quant)
    return {base: sorted(quants) for base, quants in sorted(grouped.items())}

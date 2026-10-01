"""Reading the server's model list into Models, Quants and capabilities.

Two shapes arrive here. LM Studio's own ``/api/v0/models`` reports the type and
residency we need for the vision guard and the "loaded" hint; the portable
``/v1/models`` reports neither, so a Model's vision support is left unknown
rather than guessed at.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelInfo:
    name: str
    quants: list[str] = field(default_factory=list)
    # True / False from /api/v0; None means we only had /v1 to go on.
    vision: bool | None = None
    # Likewise: None when the server never said which Quants are resident.
    loaded: frozenset[str] | None = None

    def is_loaded(self, quant: str) -> bool | None:
        """Whether that Quant is resident, so an answer starts without a load."""
        return None if self.loaded is None else quant in self.loaded


def catalog_from_v0(response: dict) -> dict[str, ModelInfo]:
    """Parse LM Studio's ``/api/v0/models``, which reports type and state."""
    quants: dict[str, list[str]] = {}
    vision: dict[str, bool] = {}
    loaded: dict[str, set[str]] = {}

    for entry in response.get("data") or []:
        model_id = entry.get("id", "")
        if not model_id or entry.get("type") == "embeddings":
            continue
        base, _, quant = model_id.partition("@")
        quants.setdefault(base, [])
        loaded.setdefault(base, set())
        if quant:
            quants[base].append(quant)
        # Any vision-capable variant makes the Model a Vision model.
        vision[base] = vision.get(base, False) or entry.get("type") == "vlm"
        if entry.get("state") == "loaded":
            loaded[base].add(quant)

    return {
        base: ModelInfo(
            name=base,
            quants=sorted(found),
            vision=vision[base],
            loaded=frozenset(loaded[base]),
        )
        for base, found in sorted(quants.items())
    }


def catalog_from_v1(response: dict) -> dict[str, ModelInfo]:
    """Parse the portable ``/v1/models``, which reports only ids.

    Embedding models can only be recognised by name here, and nothing at all
    can be said about vision support.
    """
    quants: dict[str, list[str]] = {}
    for entry in response.get("data") or []:
        model_id = entry.get("id", "")
        if not model_id or "embedding" in model_id:
            continue
        base, _, quant = model_id.partition("@")
        quants.setdefault(base, [])
        if quant:
            quants[base].append(quant)

    return {
        base: ModelInfo(name=base, quants=sorted(found), vision=None)
        for base, found in sorted(quants.items())
    }


def group_models(response: dict) -> dict[str, list[str]]:
    """Quants per Model from a ``/v1/models`` payload."""
    return {name: info.quants for name, info in catalog_from_v1(response).items()}

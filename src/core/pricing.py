"""Cálculo de costo en USD a partir de usage_metadata y config/pricing.json (sin red)."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from src.core.schemas import Usage

DEFAULT_PRICING_PATH = Path(__file__).resolve().parents[2] / "config" / "pricing.json"


class ModelPrice(BaseModel):
    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float


def load_pricing(path: Path = DEFAULT_PRICING_PATH) -> dict[str, ModelPrice]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: ModelPrice(**v) for k, v in raw.items() if not k.startswith("_")}


def _normalize(model: str) -> str:
    return model.removeprefix("models/")


def price_for(model: str, pricing: dict[str, ModelPrice]) -> ModelPrice:
    key = _normalize(model)
    if key not in pricing:
        raise KeyError(f"Modelo '{key}' no está en config/pricing.json")
    return pricing[key]


def usage_from_metadata(meta: object | None) -> Usage:
    """Lee un usage_metadata de google-genai (o cualquier objeto con esos atributos)."""
    if meta is None:
        return Usage()

    def g(name: str) -> int:
        return int(getattr(meta, name, None) or 0)

    return Usage(
        prompt_tokens=g("prompt_token_count"),
        cached_tokens=g("cached_content_token_count"),
        output_tokens=g("candidates_token_count"),
        thoughts_tokens=g("thoughts_token_count"),
    )


def cost_usd(usage: Usage, price: ModelPrice) -> float:
    """prompt_tokens incluye los cacheados: se cobran aparte a tarifa reducida.
    Los tokens de razonamiento se cobran como salida."""
    cached = min(usage.cached_tokens, usage.prompt_tokens)
    fresh = usage.prompt_tokens - cached
    out = usage.output_tokens + usage.thoughts_tokens
    total = (
        fresh * price.input_per_1m
        + cached * price.cached_input_per_1m
        + out * price.output_per_1m
    ) / 1_000_000
    return round(total, 6)

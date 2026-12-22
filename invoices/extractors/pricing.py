"""Cost of a call, from the per-model prices in config/prices.toml (USD per million tokens).

Prices live in the config file, not in code, so updating them never needs a code change.
"""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class PriceMissingError(KeyError):
    pass


@dataclass(frozen=True)
class ModelPrice:
    input: float
    output: float
    cache_write_5m: float
    cache_read: float


@lru_cache
def load_prices(path: Path) -> dict[str, ModelPrice]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if not data.get("models"):
        raise PriceMissingError(f"No [models.*] prices in {path}.")
    return {
        model: ModelPrice(
            input=float(p["input"]),
            output=float(p["output"]),
            cache_write_5m=float(p.get("cache_write_5m", p["input"])),
            cache_read=float(p.get("cache_read", p["input"])),
        )
        for model, p in data.get("models", {}).items()
    }


def price_for(prices: dict[str, ModelPrice], model: str) -> ModelPrice:
    try:
        return prices[model]
    except KeyError:
        raise PriceMissingError(
            f"No price for model '{model}'. Add it to config/prices.toml (from the official "
            "pricing page) before running it."
        ) from None


def _cost(tokens: dict[str, Any], price: ModelPrice) -> float:
    per_token = 1 / 1_000_000
    return per_token * (
        (tokens.get("input_tokens") or 0) * price.input
        + (tokens.get("output_tokens") or 0) * price.output
        + (tokens.get("cache_creation_input_tokens") or 0) * price.cache_write_5m
        + (tokens.get("cache_read_input_tokens") or 0) * price.cache_read
    )


def usage_cost(
    usage: dict[str, Any],
    requested_model: str,
    prices: dict[str, ModelPrice],
    served_model: str | None = None,
) -> float:
    """USD for one call. With server-side fallbacks the API lists every attempt in
    `usage.iterations`, each with its own model, and each is priced at its model's rates. This
    counts a declined attempt too, so it is an upper bound if such an attempt is not billed."""
    iterations = usage.get("iterations") or []
    if iterations:
        return sum(
            _cost(it, _price_or_ceiling(prices, it.get("model") or requested_model))
            for it in iterations
        )
    return _cost(usage, _price_or_ceiling(prices, served_model or requested_model))


def _price_or_ceiling(prices: dict[str, ModelPrice], model: str) -> ModelPrice:
    """A model missing from the price file (say, a fallback model) is priced at the highest
    known rates, so the cost is an upper bound rather than a guess; a warning names it."""
    if model in prices:
        return prices[model]
    log.warning("No price for model %s in the price file; using the highest known rates.", model)
    return ModelPrice(
        input=max(p.input for p in prices.values()),
        output=max(p.output for p in prices.values()),
        cache_write_5m=max(p.cache_write_5m for p in prices.values()),
        cache_read=max(p.cache_read for p in prices.values()),
    )

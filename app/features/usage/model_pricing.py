"""What a model call costs.

Prices are USD per unit, in model_prices.json. Refresh them with model_price_refresh.
"""

import json
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

PRICES_FILE = Path(__file__).with_name("model_prices.json")
_PRICES: dict[str, dict[str, dict[str, float]]] = (
    json.loads(PRICES_FILE.read_text(encoding="utf-8")) if PRICES_FILE.exists() else {}
)
# Runs on the user's own machine.
FREE_PROVIDERS = {"ollama"}

# A dated or "latest" version of a model costs the same as the model.
_VERSION = re.compile(r"[-:@](\d{4}-\d{2}-\d{2}|\d{4,8}|latest|preview|\d{3})$")


@dataclass
class UsageAmounts:
    """How much of each billable unit a call used."""

    input_tokens: int = 0
    cached_input_tokens: int = 0  # the part of input_tokens read from the provider's prompt cache
    output_tokens: int = 0
    characters: int = 0
    images: int = 0
    audio_seconds: float = 0
    video_seconds: float = 0


def cost_of(provider: str, model: str, used: UsageAmounts) -> Decimal:
    price = _prices_for(provider, model)

    def rate(unit: str) -> float:
        return price[unit] if unit in price else _typical_price(unit)

    if provider in FREE_PROVIDERS:
        return Decimal(0)
    total = 0.0
    if used.images:
        total = used.images * rate("image")
    elif used.video_seconds:
        # Some models charge per clip whatever its length.
        total = price["video"] if "video" in price and "video_second" not in price else (
            used.video_seconds * rate("video_second")
        )
    elif used.audio_seconds:
        total = used.audio_seconds * rate("audio_second")
    elif used.characters:
        if "character" not in price and "input_token" in price:
            # Speech models priced in tokens: about 4 characters a token in, 1.3 audio tokens a character out.
            total = used.characters * (price["input_token"] / 4 + price.get("output_token", 0) * 1.3)
        else:
            total = used.characters * rate("character")
    else:
        if used.input_tokens:
            full_price = rate("input_token")
            total += (used.input_tokens - used.cached_input_tokens) * full_price
            total += used.cached_input_tokens * price.get("cached_input_token", full_price)
        if used.output_tokens:
            total += used.output_tokens * rate("output_token")
    return Decimal(str(round(total, 8)))


def is_priced(provider: str, model: str) -> bool:
    """False when cost_of() has to use a typical price instead of the model's own."""
    return provider in FREE_PROVIDERS or bool(_prices_for(provider, model))


@lru_cache(maxsize=4096)
def _prices_for(provider: str, model: str) -> dict[str, float]:
    models = _PRICES.get(provider, {})
    name = model
    while True:
        if name in models:
            return models[name]
        shorter = _VERSION.sub("", name)
        if shorter == name:
            break
        name = shorter
    # The list may know only a dated version of the name we were given.
    for candidate, price in models.items():
        if candidate.startswith(name) and _VERSION.sub("", candidate) == name:
            return price
    return {}


@lru_cache(maxsize=16)
def _typical_price(unit: str) -> float:
    """Median known price of a unit, for models missing from the list."""
    known = defaultdict(list)
    for models in _PRICES.values():
        for price in models.values():
            for name, value in price.items():
                if value > 0:
                    known[name].append(value)
    return statistics.median(known[unit]) if known[unit] else 0.0

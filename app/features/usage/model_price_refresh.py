"""Rebuild model_prices.json from LiteLLM's public price list (MIT license).

Run from the repository root, then review the diff:  python -m app.features.usage.model_price_refresh
"""

import json
import re

import httpx

from app.features.usage.model_pricing import PRICES_FILE

SOURCE = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
PROVIDERS = {
    "openai": "openai", "anthropic": "anthropic", "gemini": "google", "xai": "xai",
    "mistral": "mistral", "cohere": "cohere", "cohere_chat": "cohere", "groq": "groq",
    "deepseek": "deepseek", "elevenlabs": "elevenlabs", "replicate": "replicate",
    "stability": "stability", "fal_ai": "fal",
}
# Our unit -> the first of these fields that is present.
FIELDS = {
    "input_token": ["input_cost_per_token"],
    "cached_input_token": ["cache_read_input_token_cost"],
    "output_token": ["output_cost_per_token"],
    "character": ["input_cost_per_character"],
    "image": ["output_cost_per_image", "input_cost_per_image"],
    "audio_second": ["input_cost_per_second"],
    "video_second": ["output_cost_per_second", "output_cost_per_second_720p"],
    "video": ["output_cost_per_video"],
}
UNITS_BY_MODE = {
    "image_generation": ["image"],
    "audio_speech": ["character", "input_token", "output_token"],
    "audio_transcription": ["audio_second"],
    "video_generation": ["video_second", "video"],
}


def build(source: dict) -> dict[str, dict[str, dict[str, float]]]:
    prices: dict[str, dict[str, dict[str, float]]] = {}
    for key, entry in source.items():
        provider = PROVIDERS.get(entry.get("litellm_provider", ""))
        if not provider:
            continue
        model = key.removeprefix(f"{entry['litellm_provider']}/").removeprefix("cohere/")
        # OpenAI images are priced per size and quality; use medium, 1024 x 1024.
        sized = re.fullmatch(r"(?:(\w+)/)?(\d+-x-\d+)/(.+)", model)
        if sized:
            if sized[1] not in (None, "medium", "standard") or sized[2] != "1024-x-1024":
                continue
            model = sized[3]
        units = UNITS_BY_MODE.get(entry.get("mode", ""), ["input_token", "cached_input_token", "output_token"])
        found = {}
        for unit in units:
            value = next((entry[f] for f in FIELDS[unit] if isinstance(entry.get(f), (int, float))), None)
            if value is not None:
                found[unit] = value
        if found:
            prices.setdefault(provider, {}).setdefault(model, {}).update(found)
    return {p: dict(sorted(m.items())) for p, m in sorted(prices.items())}


if __name__ == "__main__":
    known = json.loads(PRICES_FILE.read_text(encoding="utf-8"))
    prices = build(httpx.get(SOURCE, timeout=60).raise_for_status().json())
    # Models that left the list may still be in use, so they keep their last known price.
    for provider, models in known.items():
        prices[provider] = dict(sorted({**models, **prices.get(provider, {})}.items()))
    PRICES_FILE.write_text(json.dumps(prices, indent=1) + "\n", encoding="utf-8", newline="\n")
    print({provider: len(models) for provider, models in prices.items()})
 
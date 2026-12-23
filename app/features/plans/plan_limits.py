"""What each plan may use. Change limits here; everything else reads them from here."""

from dataclasses import dataclass

from app.core.settings import settings


@dataclass(frozen=True)
class PlanLimits:
    requests_per_minute: int  # every endpoint together
    model_calls_per_minute: int  # chat, embeddings, conversions, vision
    media_calls_per_minute: int  # generated images, speech and video
    tokens_per_minute: int
    max_input_tokens: int
    max_output_tokens: int | None  # None: the model's own limit


PLANS: dict[str, PlanLimits] = {
    "free": PlanLimits(30, 20, 10, 40_000, settings.MAX_INPUT_TOKENS_FREE, 4_096),
    "pro": PlanLimits(300, 200, 60, 400_000, settings.MAX_INPUT_TOKENS_PRO, None),
    "enterprise": PlanLimits(3_000, 2_000, 600, 4_000_000, settings.MAX_INPUT_TOKENS_ENTERPRISE, None),
}


def limits_for(tier: str) -> PlanLimits:
    return PLANS.get(tier, PLANS["free"])

"""Usage request and response schemas."""


from pydantic import BaseModel


class UsageSummaryItem(BaseModel):
    provider: str
    model: str
    total_requests: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    avg_latency_ms: float


class DailyUsageItem(BaseModel):
    date: str
    total_requests: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float


class BudgetStatus(BaseModel):
    monthly_budget_usd: float | None
    current_spend_usd: float
    remaining_usd: float | None
    usage_percent: float | None

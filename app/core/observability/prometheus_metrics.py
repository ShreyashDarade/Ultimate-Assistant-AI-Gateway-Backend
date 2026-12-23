"""Prometheus metrics recorded by the application."""

from prometheus_client import Counter, Gauge, Histogram

# Model calls can run for two minutes; the default buckets stop at ten seconds.
LATENCY_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120)

REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
)

REQUEST_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["method", "endpoint"],
    buckets=LATENCY_BUCKETS,
)

PROVIDER_REQUEST_COUNT = Counter(
    "provider_requests_total",
    "Total provider API calls",
    ["provider", "model", "modality", "status"],
)

PROVIDER_LATENCY = Histogram(
    "provider_request_duration_seconds",
    "Provider API call latency",
    ["provider", "model"],
    buckets=LATENCY_BUCKETS,
)

TOKENS_USED = Counter(
    "tokens_used_total",
    "Total tokens consumed",
    ["provider", "model", "direction"],  # direction: input/output
)

ESTIMATED_COST = Counter(
    "estimated_cost_usd_total",
    "Estimated API cost in USD",
    ["provider", "model"],
)

CACHE_OPERATIONS = Counter(
    "cache_operations_total",
    "Cache hits and misses",
    ["operation"],  # hit / miss
)

GUARDRAIL_HITS = Counter(
    "guardrail_hits_total",
    "Requests and replies a guardrail matched",
    ["kind", "action"],
)

ACTIVE_WEBSOCKETS = Gauge(
    "active_websocket_connections",
    "Number of active WebSocket connections",
    multiprocess_mode="livesum",
)

# 🧠 Ultimate Assistant AI Gateway

> **Multi-provider, any-to-any, BYOK AI gateway** — one API to rule all LLMs, image generators, TTS, STT, video, and embeddings.

<div align="center">

![Python](https://img.shields.io/badge/Python-3.12+-blue?style=flat-square&logo=python)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-316192?style=flat-square&logo=postgresql)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?style=flat-square&logo=redis)
![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?style=flat-square&logo=docker)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

</div>

---

## ✨ Key Features

### 🔌 13 Provider Adapters (Including Ollama)

| Provider | Chat | Vision | Image Gen | TTS | STT | Embeddings | Video |
|----------|:----:|:------:|:---------:|:---:|:---:|:----------:|:-----:|
| **OpenAI** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | — |
| **Anthropic** | ✅ | ✅ | — | — | — | — | — |
| **Google Gemini** | ✅ | ✅ | ✅ | — | — | ✅ | — |
| **Ollama** (local) | ✅ | ✅ | — | — | — | ✅ | — |
| **xAI (Grok)** | ✅ | — | — | — | — | — | — |
| **Mistral** | ✅ | — | — | — | — | ✅ | — |
| **Cohere** | ✅ | — | — | — | — | ✅ | — |
| **Groq** | ✅ | — | — | — | — | — | — |
| **DeepSeek** | ✅ | — | — | — | — | — | — |
| **ElevenLabs** | — | — | — | ✅ | ✅ | — | — |
| **Replicate** | — | — | ✅ | — | — | — | ✅ |
| **Stability AI** | — | — | ✅ | — | — | — | — |
| **Fal** | — | — | ✅ | — | — | — | ✅ |

### 🏗️ Architecture

- **Any-to-any modality routing** — text→text, text→image, image→text, text→audio, audio→text, text→video, text→vector
- **Smart routing with auto-failover** — uses only models your keys can call, automatic fallback to the next provider on failure
- **Response caching** — exact-match cache with per-user partitioning, `X-Cache` headers
- **Pipeline engine** — multi-hop conversions when no single provider can fulfill the route
- **OpenAI-compatible** — point any OpenAI SDK at `/v1` and use every provider
- **Gateway keys** — one key per app, with its own budget, rate limit, model list and expiry
- **Teams** — members share one monthly budget
- **BYOK (Bring Your Own Key)** — users store their own API keys, encrypted with rotatable Fernet keys
- **Streaming-first** — SSE and WebSocket with heartbeat keepalive
- **Auto-discovery** — add a new provider by creating `app/providers/adapters/<name>_adapter.py`

### 🔒 Security

- **MultiFernet key rotation** — rotate encryption keys with zero downtime
- **JWT with revocation** — token blacklisting via Redis, `jti` claim for per-token revocation
- **In-process key cache** — decrypted API keys never leave the process boundary (no Redis plaintext)
- **Password strength validation** — minimum length, uppercase, lowercase, digit, special character
- **Account lockout** — configurable failed login threshold with automatic unlock
- **Audit logging** — logins, key changes, admin changes and refused attempts, with IP and user agent. Never the secrets themselves

### 📊 Observability

- **Prometheus metrics** — `/metrics` endpoint with request counts, latency histograms, token usage, cost tracking
- **Request ID propagation** — `X-Request-ID` header bound to structured logs via structlog
- **OpenTelemetry tracing** — OTLP exporter for Jaeger/Tempo in production
- **Health checks** — `/health/live`, `/health/ready` (503 when Postgres or Redis is down), and a detailed `/health`
- **Alert rules** — `deploy/monitoring/alert-rules.yml`; run `make monitoring` to try them

### 🛡️ Guardrails

| Setting | Values | Default |
|---|---|---|
| `GUARDRAIL_INJECTION` | `block`, `log`, `off` | `block` |
| `GUARDRAIL_PII` | `block`, `redact`, `log`, `off` | `log` |

- **Prompt injection**: refuses attempts to override a model's instructions, also when they hide in a tool result. It matches known phrases, so it stops common attempts, not a determined attacker
- **Personal data**: emails, phone numbers, US social security numbers and card numbers, in requests and replies, including streamed ones
- **Input length**: limited by plan

### 💰 Cost, Budgets & Plans

- **Every call is metered**: chat, streaming, WebSocket, images, speech, transcription, embeddings and video
- **Real prices** for about 1,700 models, per token, image, character or second
- **Monthly budgets** that stop calls before they are sent. A call that would pass the budget gets a 402
- **Plans** limit requests, model calls and tokens per minute. Going over gives a 429 with `Retry-After`
- **Usage reports**: `GET /usage/summary`, `GET /usage/daily`, `GET /usage/budget`

### 🔧 Admin API

- `GET /admin/users`: users with their role, plan and budget
- `PATCH /admin/users/{id}`: change `role`, `tier`, `monthly_budget_usd` or `is_active`. Takes effect at once
- `GET /admin/audit-logs`: filter with `user_id` and `action`
- `GET /admin/providers/health`: circuit breaker state and model count per provider
- `POST /admin/providers/{name}/disable` and `/enable`: block a provider for everyone
- `GET /admin/stats`: system-wide totals

The first administrator has to be set in the database. Wait a minute for it to take effect:

```bash
docker compose exec postgres psql -U postgres ultimate_assistant \
  -c "UPDATE users SET role = 'admin' WHERE email = 'you@example.com'"
```

---

## 🐳 Quick Start

### Prerequisites

- **Docker** & **Docker Compose**
- **Python 3.12+** (for local development)
- At least one provider API key (or [Ollama](https://ollama.com) for free local inference)

### 1. Clone & Configure

```bash
git clone https://github.com/your-username/Ultimate-Assistant-AI-Gateway-Backend.git
cd Ultimate-Assistant-AI-Gateway-Backend
cp .env.example .env
```

Generate an encryption key:
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Paste it into `.env` as `MASTER_ENCRYPTION_KEYS=<your-key>`.

### 2. Start with Docker

```bash
docker compose up -d --build
```

This starts:
- **App** on `http://localhost:8000`
- **PostgreSQL** on `localhost:5432`
- **Redis** on `localhost:6379`
- **MinIO** (S3) on `localhost:9000`
- **Liquibase**, which creates the database schema and exits before the app starts
- **ARQ worker** for background jobs

### 3. Verify

```bash
curl http://localhost:8000/health
```

Expected:
```json
{
  "service": "ultimate-assistant",
  "version": "0.2.0",
  "redis": "ok",
  "postgres": "ok",
  "providers_loaded": 13,
  "status": "healthy"
}
```

### 4. Use the API

```bash
# Register
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "user@example.com", "password": "MyStr0ng!Pass"}'

# Add your API key (BYOK). It is checked with the provider, and the reply lists its models
curl -X POST http://localhost:8000/api/v1/keys \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"provider": "openai", "api_key": "sk-...", "label": "my-key"}'

# List the models your keys can use
curl http://localhost:8000/api/v1/models \
  -H "Authorization: Bearer <access_token>"

# Chat
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [{"role": "user", "content": "Hello!"}],
    "stream": false
  }'
```

---

## 🔌 Use It From Any App

Create a gateway key once, while logged in. It is shown only this one time:

```bash
curl -X POST http://localhost:8000/api/v1/gateway-keys \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "my app", "monthly_budget_usd": 20, "requests_per_minute": 60, "expires_in_days": 90}'
```

Then use any OpenAI SDK:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/v1", api_key="gw_...")
reply = client.chat.completions.create(
    model="anthropic/claude-opus-5-6",  # provider/model, a model id, or "auto"
    messages=[{"role": "user", "content": "Hello!"}],
)
```

- **Works with:** chat, streaming, tools, images in messages, embeddings and the model list
- **Settings** such as `response_format` or `seed` go to the provider. If it does not support one, you get a 400 instead of a wrong answer
- **A gateway key can only call models.** It cannot read conversations or files, or change the account
- **Restrict a key** with `allowed_models`, `monthly_budget_usd`, `requests_per_minute` and `expires_in_days`
- **Revoke it** with `DELETE /api/v1/gateway-keys/{id}`. It stops at once
- **LangChain embeddings:** set `check_embedding_ctx_length=False`

### Teams

1. `POST /api/v1/teams` with a `name` and `monthly_budget_usd`. You become the owner
2. `POST /api/v1/teams/{id}/members` with an `email`. The person needs an account first
3. Members create keys with `"team_id": "..."`. Those keys spend from the team's budget, not from their own

Each key still uses the provider keys of the member who made it. Owners see spend per member at `/teams/{id}/usage`, and can revoke any team key. Removing a member stops their team keys.

---

## 🦙 Ollama Support (Local LLMs)

Run any open-source LLM locally through the gateway — **no API key required**.

### Setup

1. [Install Ollama](https://ollama.com/download)
2. Pull a model:
   ```bash
   ollama pull llama3.2
   ```
3. Add "ollama" as a provider key in the gateway (use any string as the API key):
   ```bash
   curl -X POST http://localhost:8000/api/v1/keys \
     -H "Authorization: Bearer <token>" \
     -H "Content-Type: application/json" \
     -d '{"provider": "ollama", "api_key": "ollama", "label": "local"}'
   ```
4. Chat with local models:
   ```bash
   curl -X POST http://localhost:8000/api/v1/chat \
     -H "Authorization: Bearer <token>" \
     -H "Content-Type: application/json" \
     -d '{
       "provider": "ollama",
       "model": "llama3.2",
       "messages": [{"role": "user", "content": "Explain quantum computing"}],
       "stream": false
     }'
   ```

### Supported Ollama Models

| Category | Models |
|----------|--------|
| **Chat** | llama3.2, llama3.1, llama3.1:70b, mistral, mistral-nemo, phi4, gemma3, gemma3:12b, qwen3, qwen3:8b, deepseek-r1, codellama, command-r |
| **Vision** | llava, llava:13b, llava-llama3, moondream |
| **Embeddings** | nomic-embed-text, mxbai-embed-large, all-minilm |

> 💡 Ollama models run locally, so costs are **$0.00** — perfect for development, testing, or private deployments.

---

## 🔑 Models From Your Keys

You add a key first, and the gateway then shows only what that key can use.

1. `POST /keys` asks the provider which models the key can call. A rejected key gives a 422 and is not stored.
2. `GET /models` lists those models. It is empty until you add a key. Filter with `provider`, `input_modality` or `output_modality`.
3. Models are hidden if the provider retired them, refused them for your key, or is disabled by an administrator.
4. `GET /models/providers` shows each provider's status and why a list is empty.

Lists are cached for 10 minutes. Add `?refresh=true` to ask the providers again. Models the gateway has no way to call, such as realtime or moderation models, are left out. Stability does not publish a list per key, and Replicate lists every public model, so for these two the gateway checks the key and shows the models it supports.

---

## 🧭 Smart Routing & Failover

1. **Your models**: find the models your keys can use for the requested conversion
2. **Your preference**: apply `provider` and `model` if you sent them
3. **Order them**: by price, measured speed and recent reliability. Choose with `routing` in a chat request:
   - `balanced` (default): price × speed, between each provider's preferred model
   - `price`: the cheapest model on your keys
   - `latency`: the fastest model on your keys
4. **Dispatch with failover**: try the first; if it fails, try up to four more, other providers first

A provider that fails more than 5% of recent calls is moved behind healthy ones.

### Circuit Breaker

- Shared across workers via Redis
- **Closed → Open** after 5 consecutive failures
- **Open → Half-Open** after 30s recovery timeout (one probe request allowed)
- **Half-Open → Closed** if probe succeeds
- A 429 is not counted: it is one user's quota, not an outage

---

## 🔐 Function Calling / Tool Use

Works with OpenAI, Anthropic, Google, Cohere, xAI, Groq, Mistral, DeepSeek and Ollama, in one format, with and without streaming. A request with tools is never sent to a provider that would ignore them.

The reply has `tool_calls`. Run the tool, then send the conversation back with the assistant message and a `{"role": "tool", "tool_call_id": "...", "content": "..."}` message.

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [{"role": "user", "content": "What is the weather in London?"}],
    "tools": [
      {
        "type": "function",
        "function": {
          "name": "get_weather",
          "description": "Get current weather for a city",
          "parameters": {
            "type": "object",
            "properties": {
              "city": {"type": "string"}
            },
            "required": ["city"]
          }
        }
      }
    ],
    "tool_choice": "auto",
    "stream": false
  }'
```

---

## 📸🎵🎬 Media Input Reference

### Image Input

| Property | Details |
|----------|---------|
| **Endpoints** | `POST /images/vision` (URL), `POST /images/vision/upload` (file upload) |
| **Max file size** | **20 MB** |
| **Accepted formats** | PNG, JPEG, GIF, WebP, BMP, TIFF, SVG |
| **Accepted MIME types** | `image/png`, `image/jpeg`, `image/gif`, `image/webp`, `image/bmp`, `image/tiff`, `image/svg+xml` |
| **Input methods** | Public URL, base64 data URI, or multipart file upload |
| **Vision providers** | OpenAI (gpt-4o), Anthropic (Claude), Google (Gemini), Ollama (LLaVA, Moondream) |

```bash
# Via URL
curl -X POST http://localhost:8000/api/v1/images/vision \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"image_url": "https://example.com/photo.jpg", "prompt": "What is in this image?"}'

# Via file upload
curl -X POST http://localhost:8000/api/v1/images/vision/upload \
  -H "Authorization: Bearer <token>" \
  -F "file=@photo.jpg" \
  -F "prompt=Describe this image"
```

#### Image Generation (Output)

| Property | Details |
|----------|---------|
| **Endpoint** | `POST /images/generate` |
| **Prompt limit** | 4000 characters |
| **Sizes** | `256x256`, `512x512`, `1024x1024`, `1792x1024`, `1024x1792` |
| **Quality** | `standard`, `hd` |
| **Batch** | 1–4 images per request |
| **Providers** | OpenAI (gpt-image-1), Stability, Fal, Replicate |

---

### Audio Input (STT — Speech to Text)

| Property | Details |
|----------|---------|
| **Endpoint** | `POST /audio/stt` |
| **Max file size** | **25 MB** |
| **Accepted formats** | MP3, MP4, M4A, WAV, WebM, OGG, FLAC, Opus |
| **Accepted MIME types** | `audio/mpeg`, `audio/mp4`, `audio/wav`, `audio/webm`, `audio/ogg`, `audio/flac`, `audio/x-m4a` |
| **Input method** | Multipart file upload only |
| **Language hint** | Optional ISO 639-1 code (e.g. `en`, `es`, `fr`) |
| **STT providers** | OpenAI (whisper-1), ElevenLabs |

```bash
curl -X POST http://localhost:8000/api/v1/audio/stt \
  -H "Authorization: Bearer <token>" \
  -F "file=@recording.mp3" \
  -F "language=en"
```

#### Audio Generation (TTS — Text to Speech)

| Property | Details |
|----------|---------|
| **Endpoint** | `POST /audio/tts` |
| **Max text length** | 4096 characters |
| **Output formats** | `mp3`, `opus`, `aac`, `flac`, `wav`, `pcm` |
| **Voices** | alloy, ash, ballad, coral, echo, fable, onyx, nova, sage, shimmer |
| **Speed** | 0.25x to 4.0x |
| **TTS providers** | OpenAI (tts-1, tts-1-hd), ElevenLabs |

---

### Video Input / Generation

| Property | Details |
|----------|---------|
| **Text→Video** | `POST /video/generate/text` |
| **Image→Video (URL)** | `POST /video/generate/image-to-video` |
| **Image→Video (upload)** | `POST /video/generate/image-to-video/upload` |
| **Max image size** | **20 MB** (for image→video) |
| **Image formats** | PNG, JPEG, WebP |
| **Max video duration** | 30s (text→video), 15s (image→video) |
| **Prompt limit** | 4000 characters |
| **Aspect ratios** | `16:9`, `9:16`, `1:1`, `4:3` |
| **Async** | ✅ Returns `job_id` immediately — poll `GET /video/jobs/{id}` |
| **Providers** | Replicate (Kling), Fal (MiniMax) |

```bash
# Text to video
curl -X POST http://localhost:8000/api/v1/video/generate/text \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "A cat walking on the moon", "duration": 5, "aspect_ratio": "16:9"}'

# Image to video (upload)
curl -X POST http://localhost:8000/api/v1/video/generate/image-to-video/upload \
  -H "Authorization: Bearer <token>" \
  -F "file=@landscape.jpg" \
  -F "prompt=Pan slowly across the landscape" \
  -F "duration=5"

# Check job status
curl http://localhost:8000/api/v1/video/jobs/<job_id> \
  -H "Authorization: Bearer <token>"
```

---

### File Upload

| Property | Details |
|----------|---------|
| **Endpoint** | `POST /files/upload` |
| **Max file size** | **50 MB** |
| **Documents** | PDF, DOCX, TXT, CSV, Markdown, JSON, HTML, XML |
| **Images** | PNG, JPEG, GIF, WebP, SVG, BMP, TIFF |
| **Audio** | MP3, WAV, WebM, OGG, FLAC, M4A, Opus |
| **Video** | MP4, WebM, MOV |
| **Archives** | ZIP, TAR, GZ |
| **Auto-parsing** | ✅ PDF, DOCX, TXT are auto-parsed for text extraction |
| **Storage** | S3 / MinIO with pre-signed download URLs |

---

### Chat Multimodal Input

Images can be sent inline in chat messages via the `content` array:

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [{
      "role": "user",
      "content": [
        {"type": "text", "text": "What is in this image?"},
        {"type": "image_url", "image_url": "https://example.com/photo.jpg"}
      ]
    }],
    "stream": false
  }'
```

### Limits Summary

| Resource | Free Tier | Pro Tier | Enterprise |
|----------|-----------|----------|------------|
| **Image upload** | 20 MB | 20 MB | 20 MB |
| **Audio upload** | 25 MB | 25 MB | 25 MB |
| **File upload** | 50 MB | 50 MB | 50 MB |
| **Max input tokens** | 4,096 | 32,768 | 131,072 |
| **Rate limit** | 30 req/min | 300 req/min | 3,000 req/min |
| **Chat, vision, embeddings, transcription** | 20 / min | 200 / min | 2,000 / min |
| **Image, speech and video generation** | 10 / min | 60 / min | 600 / min |
| **Tokens** | 40,000 / min | 400,000 / min | 4,000,000 / min |
| **Longest reply** | 4,096 tokens | Model's limit | Model's limit |

Change these in `app/features/plans/plan_limits.py`.

### Prices and budgets

- Prices come from [LiteLLM's public list](https://github.com/BerriAI/litellm) (MIT). Refresh them with `python -m app.features.usage.model_price_refresh` and review the diff.
- A model missing from the list is charged at the median price for its kind. Check it before you rely on a tight budget.
- Before a call, its likely cost is set aside; afterwards the real cost replaces it. Parallel calls therefore cannot pass the budget together. Set `max_tokens` to make the estimate exact.
- Speech and video come back as a data URI or a provider link in `file_url`.
- Tokens the provider served from its prompt cache are charged at the cached price.
- Costs are estimates from public prices, not the provider's invoice.

---

## 📊 Monitoring

### Prometheus Metrics

Available at `http://localhost:8000/metrics`:

| Metric | Type | Description |
|--------|------|-------------|
| `http_requests_total` | Counter | Total HTTP requests by method, endpoint, status |
| `http_request_duration_seconds` | Histogram | HTTP request latency |
| `provider_requests_total` | Counter | Provider API calls by provider, model, status |
| `provider_request_duration_seconds` | Histogram | Provider API latency |
| `tokens_used_total` | Counter | Tokens consumed by provider, model, direction |
| `estimated_cost_usd_total` | Counter | Estimated API cost in USD |
| `cache_operations_total` | Counter | Cache hits and misses |
| `active_websocket_connections` | Gauge | Active WebSocket connections |
| `circuit_breaker_open` | Gauge | Circuit breaker state per provider |

### Request Tracing

Every request gets an `X-Request-ID` header (generated or propagated). All structured logs include this ID for easy correlation.

For production tracing, set `OTEL_EXPORTER_ENDPOINT` in `.env` to export spans to Jaeger or Tempo.

---

## 📁 Project Structure

```
app/
├── main.py                    # Creates the FastAPI app
├── api/                       # HTTP wiring: api_router, dependencies, health, metrics
├── features/                  # One folder per feature
│   ├── admin/
│   ├── api_keys/              # Provider keys: add, check, store
│   ├── audio/
│   ├── audit/                 # Security event log
│   ├── auth/
│   ├── chat/                  # Chat, streaming, reply cache, guardrails
│   ├── conversations/
│   ├── conversions/           # Any-to-any conversion and multi-step pipeline
│   ├── embeddings/
│   ├── files/                 # Upload, storage, parsers/
│   ├── gateway_keys/          # Keys this gateway gives to apps
│   ├── images/
│   ├── model_catalog/         # Which models the user's keys can use
│   ├── model_routing/         # Picks a model and fails over
│   ├── openai_api/            # OpenAI-compatible endpoints under /v1
│   ├── plans/                 # What each plan may use
│   ├── teams/                 # Shared budgets
│   ├── usage/                 # Metering, prices, budgets, reports
│   └── video/
├── providers/
│   ├── adapters/              # One file per provider: openai_adapter.py, ...
│   ├── contracts/             # What every adapter implements and exchanges
│   ├── registry/              # Finds adapters, shares HTTP clients
│   └── resilience/            # Retry and circuit breaker
├── db/
│   ├── database_session.py    # Primary and read-replica connections
│   ├── models/                # One table per file: user_model.py, ...
│   ├── repositories/          # All queries
│   └── liquibase/             # Schema changes
├── background_jobs/           # arq worker and its jobs
└── core/
    ├── settings.py            # Environment variables
    ├── security/              # Tokens, passwords, encryption, lockout, rate limits
    └── observability/         # Logging, metrics, tracing, middleware
deploy/
├── kubernetes/                # app/ and migration/
└── monitoring/                # Prometheus config and alert rules
docs/system-design.md          # Requirements, capacity, redundancy, deployment
```

**Naming rules**

- A folder holds one feature or one responsibility.
- A file is named `<subject>_<role>.py`: `chat_routes.py`, `chat_schemas.py`, `chat_service.py`, `file_repository.py`, `user_model.py`, `openai_adapter.py`. The name makes sense without its folder.
- Roles: `routes` (HTTP), `schemas` (request and response), `service` (logic), `repository` (queries), `model` (table), `adapter` (provider), `job` (background work).
- No `utils`, `helpers` or `common`. Code goes with the feature that uses it.

---

## 🔧 Adding a New Provider

Create one file, `app/providers/adapters/my_provider_adapter.py`:

```python
from app.providers.contracts.base_provider import BaseProvider, ChatCapable
from app.providers.contracts.capabilities import TEXT_TO_TEXT, ModalityPair
from app.providers.contracts.provider_schemas import ModelInfo

class MyProviderAdapter(BaseProvider, ChatCapable):
    name = "my_provider"
    base_url = "https://api.myprovider.com"

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {TEXT_TO_TEXT: ["my-model-v1"]}

    def get_models(self) -> list[ModelInfo]:
        """Known details and preferred defaults."""
        return [ModelInfo(id="my-model-v1", name="My Model", provider="my_provider", modalities=["text→text"])]

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        """What this key can use, as reported by the provider."""
        data = await self._get_listing("/v1/models", api_key)
        return self._build_catalog(self._describe_model(m["id"], [TEXT_TO_TEXT]) for m in data["data"])

    async def chat(self, req, api_key):
        ...

    async def stream_chat(self, req, api_key):
        ...
```

Add the base URL to `app/providers/registry/client_pool.py`:
```python
"my_provider": "https://api.myprovider.com",
```

That's it. The registry auto-discovers it at startup. ✅

---

## 🧪 Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Lint
ruff check app/
mypy app/

# Apply database changes
make migrate

# Run locally
uvicorn app.main:create_app --factory --reload --host 0.0.0.0 --port 8000
```

---

## 🗄️ Database Changes

[Liquibase](https://docs.liquibase.com) owns the schema. The app never creates or alters tables.

| Command | What it does |
|---------|--------------|
| `make migrate` | Apply pending changes |
| `make migrate-status` | List pending changes |
| `make migrate-sql` | Print the SQL without running it |
| `make migrate-rollback count=1` | Undo the last `count` changesets |

These run Liquibase in Docker. With a local install (Java 17+), use the CLI from the repository root:

```bash
liquibase --defaults-file=app/db/liquibase/liquibase.properties update
```

**To change the schema:**

1. Update the table in `app/db/models/`.
2. Add `app/db/liquibase/changelog/0002_<description>.sql` with a `--changeset` and a `--rollback` line, following `0001_baseline.sql`.
3. Add the file to the end of `db.changelog-master.yaml`.

Never edit a changeset that has already been applied. Liquibase checks its checksum and will refuse to run.

**Existing database:** if the tables already exist, run `liquibase ... changelog-sync` once instead of `update`. It marks the baseline as applied without running it. Check first that the tables match `0001_baseline.sql`.

**Deployments:** `make deploy IMAGE=...` applies changes before rolling out; see [docs/system-design.md](docs/system-design.md). During a rolling deploy old and new code share the database, so add columns first and drop old ones in a later release.

---

## 📜 License

MIT License — see [LICENSE](LICENSE) for details.
 
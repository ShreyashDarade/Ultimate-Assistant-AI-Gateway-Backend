"""Mistral adapter — chat + embeddings."""

from datetime import datetime, timezone

from app.providers.adapters.openai_compatible_chat import OpenAICompatibleChat
from app.providers.contracts.base_provider import (
    BaseProvider,
    EmbedCapable,
    embedding_response,
    texts_to_embed,
)
from app.providers.contracts.capabilities import (
    TEXT_TO_TEXT,
    TEXT_TO_VECTOR,
    Modality,
    ModalityPair,
)
from app.providers.contracts.provider_schemas import (
    ModelInfo,
    UnifiedRequest,
    UnifiedResponse,
)
from app.providers.resilience.retry_policy import with_retry


class MistralAdapter(OpenAICompatibleChat, BaseProvider, EmbedCapable):
    name = "mistral"
    base_url = "https://api.mistral.ai"
    requests_stream_usage = False  # always sent

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): ["mistral-large-latest", "mistral-medium-latest", "mistral-small-latest", "codestral-latest"],
            (Modality.TEXT, Modality.VECTOR): ["mistral-embed"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        data = await self._get_listing("/v1/models", api_key)
        now = datetime.now(timezone.utc)
        models = []
        for m in data["data"]:
            retired_at = m.get("deprecation")
            if retired_at and datetime.fromisoformat(retired_at) <= now:
                continue
            caps = m.get("capabilities") or {}
            pairs = []
            if caps.get("completion_chat"):
                pairs.append(TEXT_TO_TEXT)
            if caps.get("embedding") or "embed" in m["id"]:
                pairs.append(TEXT_TO_VECTOR)
            models.append(self._describe_model(
                m["id"], pairs, m.get("name"), m.get("max_context_length")
            ))
        return self._build_catalog(models)

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="mistral-large-latest", name="Mistral Large", provider="mistral", modalities=["text→text"], context_window=128000, max_output_tokens=8192),
            ModelInfo(id="mistral-medium-latest", name="Mistral Medium", provider="mistral", modalities=["text→text"], context_window=128000, max_output_tokens=8192),
            ModelInfo(id="mistral-small-latest", name="Mistral Small", provider="mistral", modalities=["text→text"], context_window=128000, max_output_tokens=8192),
            ModelInfo(id="codestral-latest", name="Codestral", provider="mistral", modalities=["text→text"], context_window=256000, max_output_tokens=8192),
            ModelInfo(id="mistral-embed", name="Mistral Embed", provider="mistral", modalities=["text→vector"], context_window=8192, max_output_tokens=None),
        ]

    @with_retry()
    async def embed(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        model = req.model or "mistral-embed"
        payload = {"model": model, "input": texts_to_embed(req), **req.extra}
        resp = await self.client.post("/v1/embeddings", json=payload, headers=self._headers(api_key))
        resp.raise_for_status()
        data = resp.json()
        ordered = sorted(data["data"], key=lambda item: item.get("index", 0))
        return embedding_response(
            "mistral", model, [item["embedding"] for item in ordered], data.get("usage", {}).get("total_tokens")
        )

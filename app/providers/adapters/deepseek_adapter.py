"""DeepSeek adapter — chat (OpenAI-compatible API)."""


from app.providers.adapters.openai_compatible_chat import OpenAICompatibleChat
from app.providers.contracts.base_provider import BaseProvider
from app.providers.contracts.capabilities import (
    TEXT_TO_TEXT,
    Modality,
    ModalityPair,
)
from app.providers.contracts.provider_schemas import (
    ModelInfo,
)


class DeepSeekAdapter(OpenAICompatibleChat, BaseProvider):
    name = "deepseek"
    base_url = "https://api.deepseek.com"

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): ["deepseek-chat", "deepseek-reasoner"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        data = await self._get_listing("/models", api_key)
        return self._build_catalog(
            self._describe_model(m["id"], [TEXT_TO_TEXT]) for m in data["data"]
        )

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="deepseek-chat", name="DeepSeek V3", provider="deepseek", modalities=["text→text"], context_window=65536, max_output_tokens=8192),
            ModelInfo(id="deepseek-reasoner", name="DeepSeek R1", provider="deepseek", modalities=["text→text"], context_window=65536, max_output_tokens=8192),
        ]

"""xAI adapter — Grok chat + vision (OpenAI-compatible API)."""


from app.providers.adapters.openai_compatible_chat import OpenAICompatibleChat
from app.providers.contracts.base_provider import BaseProvider, VisionCapable
from app.providers.contracts.capabilities import (
    IMAGE_TO_TEXT,
    TEXT_TO_TEXT,
    Modality,
    ModalityPair,
)
from app.providers.contracts.provider_schemas import (
    ModelInfo,
    UnifiedRequest,
    UnifiedResponse,
)


class XAIAdapter(OpenAICompatibleChat, BaseProvider, VisionCapable):
    name = "xai"
    base_url = "https://api.x.ai"
    chat_features = frozenset({"tools", "images"})

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): ["grok-3", "grok-3-fast", "grok-3-mini", "grok-3-mini-fast"],
            (Modality.IMAGE, Modality.TEXT): ["grok-3", "grok-3-fast"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        data = await self._get_listing("/v1/language-models", api_key)
        return self._build_catalog(
            self._describe_model(
                m["id"],
                [TEXT_TO_TEXT, IMAGE_TO_TEXT] if "image" in m.get("input_modalities", []) else [TEXT_TO_TEXT],
            )
            for m in data["models"]
        )

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="grok-3", name="Grok 3", provider="xai", modalities=["text→text", "image→text"], context_window=131072, max_output_tokens=16384),
            ModelInfo(id="grok-3-fast", name="Grok 3 Fast", provider="xai", modalities=["text→text", "image→text"], context_window=131072, max_output_tokens=16384),
            ModelInfo(id="grok-3-mini", name="Grok 3 Mini", provider="xai", modalities=["text→text"], context_window=131072, max_output_tokens=16384),
            ModelInfo(id="grok-3-mini-fast", name="Grok 3 Mini Fast", provider="xai", modalities=["text→text"], context_window=131072, max_output_tokens=16384),
        ]

    async def image_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        return await self._ask_about_image(req, api_key)
 
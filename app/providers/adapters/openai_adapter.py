"""OpenAI adapter — chat, image gen, vision, TTS, STT, embeddings."""

import re

from app.providers.adapters.openai_compatible_chat import OpenAICompatibleChat
from app.providers.adapters.openai_mapping import (
    SPEECH_MIME_TYPES,
    to_image_request,
    to_stt_request,
    to_tts_request,
)
from app.providers.contracts.base_provider import (
    BaseProvider,
    EmbedCapable,
    ImageGenCapable,
    STTCapable,
    TTSCapable,
    VisionCapable,
    embedding_response,
    texts_to_embed,
    to_data_uri,
)
from app.providers.contracts.capabilities import (
    AUDIO_TO_TEXT,
    IMAGE_TO_TEXT,
    TEXT_TO_AUDIO,
    TEXT_TO_IMAGE,
    TEXT_TO_TEXT,
    TEXT_TO_VECTOR,
    Modality,
    ModalityPair,
)
from app.providers.contracts.provider_schemas import (
    MediaResult,
    ModelInfo,
    UnifiedRequest,
    UnifiedResponse,
)
from app.providers.resilience.retry_policy import with_retry

# Models that need an API other than the ones this adapter calls.
_OTHER_API = re.compile(
    r"realtime|moderation|audio|codex|-pro\b|deep-research|computer-use|instruct|search|live|sora"
)


def _modalities_of(model_id: str) -> list[ModalityPair]:
    """OpenAI's model list carries no capabilities, so infer them from the id."""
    base = model_id.split(":")[1] if model_id.startswith("ft:") else model_id
    if "embedding" in base:
        return [TEXT_TO_VECTOR]
    if "whisper" in base or "transcribe" in base:
        return [AUDIO_TO_TEXT]
    if "tts" in base:
        return [TEXT_TO_AUDIO]
    if "image" in base or base.startswith("dall-e"):
        return [TEXT_TO_IMAGE]
    if _OTHER_API.search(base) or not re.match(r"gpt-|chatgpt-|o\d", base):
        return []
    if re.match(r"gpt-3|gpt-4(-\d{4})?$|o1-mini|o3-mini", base):
        return [TEXT_TO_TEXT]
    return [TEXT_TO_TEXT, IMAGE_TO_TEXT]


class OpenAIAdapter(OpenAICompatibleChat, BaseProvider, ImageGenCapable, VisionCapable, TTSCapable, STTCapable, EmbedCapable):
    name = "openai"
    base_url = "https://api.openai.com"
    chat_features = frozenset({"tools", "images"})
    max_tokens_field = "max_completion_tokens"

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def _accepts_temperature(self, model: str) -> bool:
        # Reasoning models reject any temperature other than their default.
        return not re.match(r"o\d|gpt-[5-9]", model)

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "o3", "o4-mini"],
            (Modality.TEXT, Modality.IMAGE): ["gpt-image-1"],
            (Modality.IMAGE, Modality.TEXT): ["gpt-4o", "gpt-4o-mini"],
            (Modality.TEXT, Modality.AUDIO): ["tts-1", "tts-1-hd"],
            (Modality.AUDIO, Modality.TEXT): ["whisper-1"],
            (Modality.TEXT, Modality.VECTOR): ["text-embedding-3-small", "text-embedding-3-large"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        data = await self._get_listing("/v1/models", api_key)
        return self._build_catalog(
            self._describe_model(m["id"], _modalities_of(m["id"])) for m in data["data"]
        )

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="gpt-4o", name="GPT-4o", provider="openai", modalities=["text→text", "image→text"], context_window=128000, max_output_tokens=16384),
            ModelInfo(id="gpt-4o-mini", name="GPT-4o Mini", provider="openai", modalities=["text→text", "image→text"], context_window=128000, max_output_tokens=16384),
            ModelInfo(id="gpt-4.1", name="GPT-4.1", provider="openai", modalities=["text→text"], context_window=1047576, max_output_tokens=32768),
            ModelInfo(id="gpt-4.1-mini", name="GPT-4.1 Mini", provider="openai", modalities=["text→text"], context_window=1047576, max_output_tokens=32768),
            ModelInfo(id="gpt-4.1-nano", name="GPT-4.1 Nano", provider="openai", modalities=["text→text"], context_window=1047576, max_output_tokens=32768),
            ModelInfo(id="o3", name="o3", provider="openai", modalities=["text→text"], context_window=200000, max_output_tokens=100000),
            ModelInfo(id="o4-mini", name="o4 Mini", provider="openai", modalities=["text→text"], context_window=200000, max_output_tokens=100000),
            ModelInfo(id="gpt-image-1", name="GPT Image 1", provider="openai", modalities=["text→image"], context_window=None, max_output_tokens=None),
            ModelInfo(id="tts-1", name="TTS-1", provider="openai", modalities=["text→audio"], context_window=None, max_output_tokens=None),
            ModelInfo(id="tts-1-hd", name="TTS-1 HD", provider="openai", modalities=["text→audio"], context_window=None, max_output_tokens=None),
            ModelInfo(id="whisper-1", name="Whisper", provider="openai", modalities=["audio→text"], context_window=None, max_output_tokens=None),
            ModelInfo(id="text-embedding-3-small", name="Embedding 3 Small", provider="openai", modalities=["text→vector"], context_window=8191, max_output_tokens=None),
            ModelInfo(id="text-embedding-3-large", name="Embedding 3 Large", provider="openai", modalities=["text→vector"], context_window=8191, max_output_tokens=None),
        ]

    @with_retry()
    async def text_to_image(self, req: UnifiedRequest, api_key: str) -> MediaResult:
        payload = to_image_request(req)
        resp = await self.client.post("/v1/images/generations", json=payload, headers=self._headers(api_key))
        resp.raise_for_status()
        image = resp.json()["data"][0]
        return MediaResult(
            file_url=image.get("url") or to_data_uri(image["b64_json"], "image/png"),
            mime_type="image/png",
            model=payload["model"],
            provider="openai",
        )

    async def image_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        return await self._ask_about_image(req, api_key)

    @with_retry()
    async def text_to_speech(self, req: UnifiedRequest, api_key: str) -> MediaResult:
        payload = to_tts_request(req)
        resp = await self.client.post("/v1/audio/speech", json=payload, headers=self._headers(api_key))
        resp.raise_for_status()
        mime_type = SPEECH_MIME_TYPES.get(payload["response_format"], "audio/mpeg")
        return MediaResult(
            file_url=to_data_uri(resp.content, mime_type),
            mime_type=mime_type,
            model=payload["model"],
            provider="openai",
        )

    @with_retry()
    async def speech_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        headers = {"Authorization": f"Bearer {api_key}"}
        files = {"file": ("audio.webm", req.input_data, "audio/webm")}
        data = to_stt_request(req)
        resp = await self.client.post("/v1/audio/transcriptions", data=data, files=files, headers=headers)
        resp.raise_for_status()
        result = resp.json()
        return UnifiedResponse(content=result["text"], model=data["model"], provider="openai")

    @with_retry()
    async def embed(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        model = req.model or "text-embedding-3-small"
        payload = {"model": model, "input": texts_to_embed(req), **req.extra}
        resp = await self.client.post("/v1/embeddings", json=payload, headers=self._headers(api_key))
        resp.raise_for_status()
        data = resp.json()
        ordered = sorted(data["data"], key=lambda item: item.get("index", 0))
        return embedding_response(
            "openai", model, [item["embedding"] for item in ordered], data.get("usage", {}).get("total_tokens")
        )
 
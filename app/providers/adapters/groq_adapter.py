"""Groq adapter — ultra-fast chat inference + Whisper STT (OpenAI-compatible)."""

import re

from app.providers.adapters.openai_compatible_chat import OpenAICompatibleChat
from app.providers.contracts.base_provider import BaseProvider, STTCapable
from app.providers.contracts.capabilities import (
    AUDIO_TO_TEXT,
    TEXT_TO_TEXT,
    Modality,
    ModalityPair,
)
from app.providers.contracts.provider_schemas import (
    ModelInfo,
    UnifiedRequest,
    UnifiedResponse,
)
from app.providers.resilience.retry_policy import with_retry


class GroqAdapter(OpenAICompatibleChat, BaseProvider, STTCapable):
    name = "groq"
    base_url = "https://api.groq.com/openai"

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.TEXT): ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "gemma2-9b-it", "mixtral-8x7b-32768"],
            (Modality.AUDIO, Modality.TEXT): ["whisper-large-v3", "whisper-large-v3-turbo"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        data = await self._get_listing("/v1/models", api_key)
        models = []
        for m in data["data"]:
            model_id = m["id"]
            if not m.get("active", True) or re.search(r"tts|orpheus|guard", model_id):
                continue
            pairs = [AUDIO_TO_TEXT] if "whisper" in model_id else [TEXT_TO_TEXT]
            models.append(self._describe_model(
                model_id, pairs, None, m.get("context_window"), m.get("max_completion_tokens")
            ))
        return self._build_catalog(models)

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="llama-3.3-70b-versatile", name="Llama 3.3 70B", provider="groq", modalities=["text→text"], context_window=128000, max_output_tokens=32768),
            ModelInfo(id="llama-3.1-8b-instant", name="Llama 3.1 8B", provider="groq", modalities=["text→text"], context_window=131072, max_output_tokens=8192),
            ModelInfo(id="gemma2-9b-it", name="Gemma 2 9B", provider="groq", modalities=["text→text"], context_window=8192, max_output_tokens=8192),
            ModelInfo(id="mixtral-8x7b-32768", name="Mixtral 8x7B", provider="groq", modalities=["text→text"], context_window=32768, max_output_tokens=32768),
            ModelInfo(id="whisper-large-v3", name="Whisper Large V3", provider="groq", modalities=["audio→text"], context_window=None, max_output_tokens=None),
            ModelInfo(id="whisper-large-v3-turbo", name="Whisper Large V3 Turbo", provider="groq", modalities=["audio→text"], context_window=None, max_output_tokens=None),
        ]

    @with_retry()
    async def speech_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse:
        headers = {"Authorization": f"Bearer {api_key}"}
        files = {"file": ("audio.webm", req.input_data, "audio/webm")}
        data = {"model": req.model or "whisper-large-v3-turbo"}
        resp = await self.client.post("/v1/audio/transcriptions", data=data, files=files, headers=headers)
        resp.raise_for_status()
        result = resp.json()
        return UnifiedResponse(content=result["text"], model=data["model"], provider="groq")
 
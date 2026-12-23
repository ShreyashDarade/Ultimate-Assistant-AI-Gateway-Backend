import base64
import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Iterable
from typing import Any, Protocol, runtime_checkable

import httpx

from app.core.exceptions import ProviderError, ProviderKeyRejected
from app.providers.contracts.capabilities import IMAGE_TO_TEXT, ModalityPair, pair_label
from app.providers.contracts.provider_schemas import (
    Chunk,
    MediaResult,
    ModelInfo,
    UnifiedRequest,
    UnifiedResponse,
)

LISTING_TIMEOUT_SECONDS = 15.0


def to_data_uri(content: bytes | str, mime_type: str) -> str:
    """Media a provider returns inline (bytes or base64) as a URL the client can use directly."""
    data = content if isinstance(content, str) else base64.b64encode(content).decode()
    return f"data:{mime_type};base64,{data}"


# A Gemini tool call carries a signature that must come back with the result. Clients keep a
# call's id but drop unknown fields, so the Google adapter puts the signature in the id.
SIGNATURE_MARK = "~"


def without_signatures(messages: list[dict]) -> list[dict]:
    """The same messages with plain tool-call ids, for every provider except Google."""
    result = []
    for msg in messages:
        if msg.get("tool_calls"):
            calls = [{**c, "id": c["id"].split(SIGNATURE_MARK)[0]} for c in msg["tool_calls"]]
            msg = {**msg, "tool_calls": calls}
        if msg.get("tool_call_id"):
            msg = {**msg, "tool_call_id": msg["tool_call_id"].split(SIGNATURE_MARK)[0]}
        result.append(msg)
    return result


def embedding_response(
    provider: str, model: str, embeddings: list[list[float]], input_tokens: int | None
) -> UnifiedResponse:
    return UnifiedResponse(
        content=json.dumps(embeddings[0]),
        embeddings=embeddings,
        model=model,
        provider=provider,
        input_tokens=input_tokens,
    )


def texts_to_embed(req: UnifiedRequest) -> list[str]:
    return req.inputs or [req.prompt or ""]


@runtime_checkable
class ChatCapable(Protocol):
    async def chat(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse: ...
    async def stream_chat(self, req: UnifiedRequest, api_key: str) -> AsyncIterator[Chunk]: ...


@runtime_checkable
class ImageGenCapable(Protocol):
    async def text_to_image(self, req: UnifiedRequest, api_key: str) -> MediaResult: ...


@runtime_checkable
class VisionCapable(Protocol):
    async def image_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse: ...


@runtime_checkable
class TTSCapable(Protocol):
    async def text_to_speech(self, req: UnifiedRequest, api_key: str) -> MediaResult: ...


@runtime_checkable
class STTCapable(Protocol):
    async def speech_to_text(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse: ...


@runtime_checkable
class EmbedCapable(Protocol):
    async def embed(self, req: UnifiedRequest, api_key: str) -> UnifiedResponse: ...


@runtime_checkable
class VideoGenCapable(Protocol):
    async def text_to_video(self, req: UnifiedRequest, api_key: str) -> MediaResult: ...
    async def image_to_video(self, req: UnifiedRequest, api_key: str) -> MediaResult: ...


class BaseProvider(ABC):
    """Base class for all provider adapters."""

    name: str  # e.g. "openai", "anthropic"
    base_url: str
    # What chat can carry besides text: "tools", "images". Requests that need more go elsewhere.
    chat_features: frozenset[str] = frozenset()
    # Which of the extra OpenAI-style settings chat understands. None: all of them.
    chat_settings: frozenset[str] | None = frozenset()

    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    @abstractmethod
    def _headers(self, api_key: str) -> dict: ...

    @abstractmethod
    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        """Return {(input_mod, output_mod): [model_ids]} this provider supports."""
        ...

    @abstractmethod
    def get_models(self) -> list[ModelInfo]:
        """Return the built-in catalog: known details and preferred defaults."""
        ...

    @abstractmethod
    async def list_models(self, api_key: str) -> list[ModelInfo]:
        """Ask the provider which models this key can use.

        Raises ProviderKeyRejected if the key is refused, or ProviderError if the
        provider cannot be reached or will not list models for this key.
        """
        ...

    async def _get_listing(
        self,
        url: str,
        api_key: str,
        params: dict | None = None,
        headers: dict | None = None,
    ) -> Any:
        """GET a listing endpoint. Bypasses the circuit breaker: a bad key is not an outage."""
        try:
            resp = await self.client.get(
                url,
                params=params,
                headers=headers or self._headers(api_key),
                timeout=LISTING_TIMEOUT_SECONDS,
            )
        except UnicodeEncodeError as e:  # key contains characters no header can carry
            raise ProviderKeyRejected(self.name) from e
        except httpx.HTTPError as e:
            raise ProviderError(self.name, f"Could not list models ({type(e).__name__})") from e

        # Google, xAI and ElevenLabs answer a bad key with 400 rather than 401.
        refused = resp.status_code == 401 or (
            resp.status_code == 400 and "key" in resp.text.lower()
        )
        # ElevenLabs also uses 401 for a valid key that lacks one permission.
        if refused and "missing_permissions" not in resp.text:
            raise ProviderKeyRejected(self.name)
        if resp.is_error:
            raise ProviderError(self.name, f"Could not list models (HTTP {resp.status_code})")
        return resp.json()

    def _describe_model(
        self,
        model_id: str,
        pairs: list[ModalityPair],
        name: str | None = None,
        context_window: int | None = None,
        max_output_tokens: int | None = None,
    ) -> ModelInfo | None:
        """Build ModelInfo for a listed model, or None if this adapter cannot call it."""
        supported = self.get_capabilities()
        labels = [pair_label(p) for p in pairs if p in supported]
        if not labels:
            return None
        known = next((m for m in self.get_models() if m.id == model_id), None)
        if known:
            return known.model_copy(update={"modalities": labels})
        return ModelInfo(
            id=model_id,
            name=name or model_id,
            provider=self.name,
            modalities=labels,
            context_window=context_window,
            max_output_tokens=max_output_tokens,
            supports_vision=pair_label(IMAGE_TO_TEXT) in labels,
        )

    def _build_catalog(self, models: Iterable[ModelInfo | None]) -> list[ModelInfo]:
        """Drop unusable and duplicate models; put our preferred defaults first."""
        unique = {m.id: m for m in models if m}
        preferred = [m.id for m in self.get_models() if m.id in unique]
        return [unique.pop(i) for i in preferred] + list(unique.values())

"""Model catalog — the models a user's own API keys can use right now.

Each provider is asked what the key can access. The answer is cached per key, then
filtered on every read: models that refused the key and providers that are disabled
or down are left out.
"""

import asyncio
import time
import uuid

from cryptography.fernet import InvalidToken
from redis.asyncio import Redis

from app.core.exceptions import AppException, ProviderError, ProviderKeyMissing, ProviderKeyRejected
from app.core.observability.logging_setup import get_logger
from app.core.security.api_key_encryption import decrypt_api_key
from app.core.settings import settings
from app.db.models.api_key_model import ApiKey
from app.features.api_keys.api_key_service import ApiKeyService
from app.features.gateway_keys.gateway_key_service import GatewayKeyContext
from app.providers.contracts.base_provider import BaseProvider
from app.providers.contracts.capabilities import IMAGE_TO_TEXT, Modality, pair_label
from app.providers.contracts.provider_schemas import ModelInfo, ProviderInfo
from app.providers.registry.provider_registry import ProviderRegistry
from app.providers.resilience.circuit_breaker import circuit_breaker

logger = get_logger(__name__)

# Failed listings are cached briefly so an outage is not hit on every request.
FAILURE_TTL_SECONDS = 30


class ModelCatalogService:
    def __init__(self, registry: ProviderRegistry, key_service: ApiKeyService, redis: Redis):
        self.registry = registry
        self.key_service = key_service
        self.redis = redis

    async def discover(self, provider: BaseProvider, api_key: str) -> ProviderInfo:
        """Ask the provider directly. Raises ProviderKeyRejected if it refuses the key."""
        try:
            models = await provider.list_models(api_key)
        except ProviderKeyRejected:
            raise
        except ProviderError as e:
            return ProviderInfo(
                name=provider.name, models=[], capabilities=[], status="unavailable", detail=e.message
            )
        except Exception as e:  # an unexpected response must not hide the other providers
            logger.warning("model_listing_failed", provider=provider.name, error=repr(e))
            return ProviderInfo(
                name=provider.name, models=[], capabilities=[], status="unavailable",
                detail="The provider returned a model list in an unexpected format",
            )
        return _with_models(ProviderInfo(name=provider.name, models=[], capabilities=[]), models)

    async def list_providers(self, user_id: uuid.UUID, refresh: bool = False) -> list[ProviderInfo]:
        """One entry per provider the user has a key for."""
        keys = await self.key_service.list_newest_per_provider(user_id)
        await self.key_service.release_connection()
        found = await asyncio.gather(*(self._for_key(k, refresh) for k in keys))
        return [info for info in found if info]

    async def list_callable(self, user_id: uuid.UUID, gateway_key: GatewayKeyContext | None) -> list[ModelInfo]:
        """list_models(), limited to what the gateway key in use allows."""
        models = await self.list_models(user_id)
        return [m for m in models if gateway_key is None or gateway_key.allows(m.provider, m.id)]

    async def list_models(self, user_id: uuid.UUID, refresh: bool = False) -> list[ModelInfo]:
        return [m for info in await self.list_providers(user_id, refresh) for m in info.models]

    async def find_candidates(
        self,
        user_id: uuid.UUID,
        input_modality: str,
        output_modality: str,
        needs_images: bool = False,
    ) -> list[tuple[str, str]]:
        """(provider, model) pairs the user can call for a conversion, best default first."""
        pair = (Modality(input_modality), Modality(output_modality))
        label = pair_label(pair)
        providers = await self.list_providers(user_id)

        candidates = []
        for info in providers:
            models = [
                m.id
                for m in info.models
                if label in m.modalities and (not needs_images or pair_label(IMAGE_TO_TEXT) in m.modalities)
            ]
            if info.status == "unavailable":
                # Listing failed but the key may still work (it can lack list permission).
                adapter = self.registry.get_provider(info.name)
                models = adapter.get_capabilities().get(pair, []) if adapter else []
            candidates += [(info.name, model_id) for model_id in models]
        if candidates:
            return candidates

        capable = sorted({p for p, _ in self.registry.get_capable_providers(input_modality, output_modality)})
        if not any(info.name in capable for info in providers):
            raise ProviderKeyMissing(", ".join(capable))
        problems = [f"{i.name}: {i.detail}" for i in providers if i.name in capable and i.detail]
        raise AppException(
            f"None of your keys can use a {label} model",
            status_code=400,
            detail="; ".join(problems) or None,
        )

    async def store(self, key_id: uuid.UUID, info: ProviderInfo) -> None:
        ttl = settings.MODEL_CATALOG_TTL_SECONDS if info.status == "healthy" else FAILURE_TTL_SECONDS
        await self.redis.setex(f"models:{key_id}", ttl, info.model_dump_json())

    async def record_refusal(self, user_id: uuid.UUID, provider: str, model: str, status_code: int) -> None:
        """Learn from a failed call: hide a model the key may not use, or recheck the key."""
        keys = await self.key_service.list_newest_per_provider(user_id)
        await self.key_service.release_connection()
        key = next((k for k in keys if k.provider == provider), None)
        if not key:
            return
        if status_code == 401:
            await self.redis.delete(f"models:{key.id}")
        elif status_code in (403, 404):
            until = time.time() + settings.MODEL_BLOCK_TTL_SECONDS
            await self.redis.zadd(f"models:blocked:{key.id}", {model: until})
            await self.redis.expire(f"models:blocked:{key.id}", settings.MODEL_BLOCK_TTL_SECONDS)
            logger.info("model_blocked_for_key", provider=provider, model=model, key_id=str(key.id))

    async def _for_key(self, key: ApiKey, refresh: bool) -> ProviderInfo | None:
        provider = self.registry.get_provider(key.provider)
        if not provider:
            return None

        state = await circuit_breaker.state(key.provider)
        if state in ("disabled", "open"):
            return ProviderInfo(
                name=key.provider, models=[], capabilities=[],
                status="disabled" if state == "disabled" else "unavailable",
                detail="Disabled by an administrator" if state == "disabled"
                else "The provider is failing and is paused for a moment",
            )

        if refresh:
            await self.redis.delete(f"models:{key.id}", f"models:blocked:{key.id}")
        cached = await self.redis.get(f"models:{key.id}")
        if cached:
            info = ProviderInfo.model_validate_json(cached)
        else:
            info = await self._discover_stored_key(provider, key)
            await self.store(key.id, info)

        blocked = set(await self.redis.zrangebyscore(f"models:blocked:{key.id}", time.time(), "+inf"))
        return _with_models(info, [m for m in info.models if m.id not in blocked])

    async def _discover_stored_key(self, provider: BaseProvider, key: ApiKey) -> ProviderInfo:
        try:
            return await self.discover(provider, decrypt_api_key(key.encrypted_key))
        except ProviderKeyRejected as e:
            status, detail = "key_rejected", e.message
        except InvalidToken:
            status, detail = "key_rejected", "The stored key can no longer be decrypted; add it again"
        return ProviderInfo(name=provider.name, models=[], capabilities=[], status=status, detail=detail)


def _with_models(info: ProviderInfo, models: list[ModelInfo]) -> ProviderInfo:
    capabilities = list(dict.fromkeys(label for m in models for label in m.modalities))
    return info.model_copy(update={"models": models, "capabilities": capabilities})

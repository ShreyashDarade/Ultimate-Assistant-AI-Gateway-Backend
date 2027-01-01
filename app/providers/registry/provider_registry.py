"""Provider registry — finds and loads every provider adapter at startup.

Adding a provider means adding one file, `app/providers/adapters/<name>_adapter.py`.
"""

import importlib
import pkgutil

from app.core.observability.logging_setup import get_logger
from app.providers import adapters
from app.providers.contracts.base_provider import BaseProvider
from app.providers.contracts.capabilities import CapabilityMap, build_capability_map
from app.providers.registry.client_pool import ClientPool

logger = get_logger(__name__)


def discover_adapters() -> list[type[BaseProvider]]:
    """Find the provider class in every `app/providers/adapters/*_adapter.py`."""
    found: list[type[BaseProvider]] = []
    for _, name, _ in pkgutil.iter_modules(adapters.__path__):
        if not name.endswith("_adapter"):
            continue
        try:
            module = importlib.import_module(f"{adapters.__name__}.{name}")
        except Exception as e:  # one broken adapter must not stop the others
            logger.warning("adapter_discover_error", module=name, error=str(e))
            continue
        found += [
            cls
            for cls in vars(module).values()
            if isinstance(cls, type)
            and issubclass(cls, BaseProvider)
            and cls.__module__ == module.__name__
        ]
    return found


class ProviderRegistry:
    """Loads all provider adapters and builds the capability map at startup."""

    def __init__(self, client_pool: ClientPool):
        self.client_pool = client_pool
        self.providers: dict[str, BaseProvider] = {}
        self.capability_map: CapabilityMap = {}

    def load_all(self) -> None:
        adapter_classes = discover_adapters()

        for cls in adapter_classes:
            try:
                client = self.client_pool.get(cls.name)
                adapter = cls(client)
                self.providers[adapter.name] = adapter
                logger.info("provider_loaded", provider=adapter.name)
            except Exception as e:
                logger.warning(
                    "provider_load_failed", provider=cls.name, error=str(e)
                )

        self.capability_map = build_capability_map(self.providers)
        total_caps = sum(len(v) for v in self.capability_map.values())
        logger.info(
            "capability_map_built",
            providers=len(self.providers),
            conversions=len(self.capability_map),
            total_entries=total_caps,
        )

    def get_provider(self, name: str) -> BaseProvider | None:
        return self.providers.get(name)

    def get_capable_providers(
        self, input_mod: str, output_mod: str
    ) -> list[tuple[str, str]]:
        """Return [(provider_name, model_id)] for a given modality conversion."""
        from app.providers.contracts.capabilities import Modality

        key = (Modality(input_mod), Modality(output_mod))
        return self.capability_map.get(key, [])
 
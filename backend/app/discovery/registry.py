"""The providers this process can query, each with its own limiter (OSINT_DESIGN.md §4)."""

from collections.abc import Iterable, Mapping

from app.core.config import Settings
from app.core.errors import ApiError
from app.discovery.contract import DiscoveryAdapter
from app.discovery.limiter import ProviderLimiter
from app.discovery.providers.gdelt import GdeltAdapter
from app.discovery.providers.rdap import RdapAdapter
from app.discovery.providers.wikidata import WikidataAdapter
from app.ingestion.collect import Collector
from app.ingestion.fetcher import SafeFetcher


class ProviderNotAvailable(ApiError):
    status_code = 422
    code = "provider_not_available"
    message = "This discovery provider is not available."


class ProviderRegistry:
    def __init__(self, adapters: Iterable[DiscoveryAdapter]) -> None:
        self._by_name: dict[str, DiscoveryAdapter] = {a.name: a for a in adapters}

    def get(self, name: str) -> DiscoveryAdapter:
        adapter = self._by_name.get(name)
        if adapter is None:
            raise ProviderNotAvailable()
        return adapter

    def all(self) -> list[DiscoveryAdapter]:
        return list(self._by_name.values())

    def collectors(self) -> Mapping[str, Collector]:
        """Adapters by the `retrieval_method` of the sources they collect. GDELT does
        not collect: its articles are fetched as pages."""
        return {
            a.retrieval_method: a for a in self._by_name.values() if getattr(a, "collects", True)
        }


def build_providers(settings: Settings, fetcher: SafeFetcher) -> ProviderRegistry:
    return ProviderRegistry(
        [
            WikidataAdapter(
                fetcher,
                ProviderLimiter("Wikidata", settings.wikidata_min_interval_s),
                max_wait_s=settings.discovery_max_wait_s,
            ),
            RdapAdapter(
                fetcher,
                ProviderLimiter("RDAP", settings.rdap_min_interval_s),
                max_wait_s=settings.discovery_max_wait_s,
            ),
            GdeltAdapter(fetcher, ProviderLimiter("GDELT", settings.gdelt_min_interval_s)),
        ]
    )

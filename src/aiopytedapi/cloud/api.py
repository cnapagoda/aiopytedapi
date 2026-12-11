"""The interface the energy-site client and key registration need from a
Tesla cloud backend, and the types the backends share.

Two backends provide it: :class:`~aiopytedapi.cloud.owner_api.OwnerApi` (the
Tesla app's own API) and :class:`~aiopytedapi.cloud.fleet_api.FleetApi`
(Tesla's official Fleet API).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Protocol, Union

from .auth import OwnerToken

DEFAULT_USER_AGENT = "aiopytedapi"
DEFAULT_TIMEOUT = 10.0

#: Called with each refreshed token, to save it. It may be a plain function
#: or an async one, which is awaited. Either runs in the event loop: do file
#: I/O in an async one (such as ``save_token_async``).
TokenCallback = Callable[[OwnerToken], Union[Awaitable[None], None]]


@dataclass(frozen=True, repr=False)
class EnergySite:
    """One energy site of the account (an Owner API product with an
    ``energy_site_id``).

    ``din`` is the site's gateway ID ("" when Tesla gives none);
    ``site_name`` is None when the site has no name. ``repr`` hides the IDs."""

    site_id: int
    din: str
    site_name: str | None
    resource_type: str | None

    @property
    def name(self) -> str:
        """The site's name, or its ID when it has none."""
        return self.site_name or str(self.site_id)

    @classmethod
    def from_product(cls, product: Mapping[str, Any]) -> EnergySite | None:
        """The site in a product list entry, or None for a product that is
        not an energy site."""
        raw_id = product.get("energy_site_id")
        if raw_id is None or isinstance(raw_id, bool):
            return None
        try:
            site_id = int(raw_id)
        except (TypeError, ValueError):
            return None
        name = product.get("site_name")
        kind = product.get("resource_type")
        return cls(
            site_id=site_id,
            din=str(product.get("gateway_id") or ""),
            site_name=str(name) if name else None,
            resource_type=str(kind) if kind else None,
        )

    def __repr__(self) -> str:
        return f"EnergySite(resource_type={self.resource_type!r})"


class CloudApi(Protocol):
    """What :class:`~aiopytedapi.cloud.site.EnergySiteClient` and
    :func:`~aiopytedapi.cloud.registration.register_key` use of a cloud
    backend: authenticated requests and the product list."""

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        json: Any = None,
    ) -> Any:
        """One call (``path`` relative to the API base); returns the decoded
        JSON answer."""
        ...

    async def products(self) -> list[dict[str, Any]]:
        """The account's products."""
        ...


__all__ = ["DEFAULT_TIMEOUT", "DEFAULT_USER_AGENT", "CloudApi", "EnergySite", "TokenCallback"]

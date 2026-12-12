"""The Tesla Owner API (owner-api.teslamotors.com): authenticated requests,
with the access token refreshed once when Tesla answers HTTP 401, and the
account's energy sites.

The request handling follows TeslaPy (MIT, Tim Dorssers) as vendored and
patched by pypowerwall (MIT, Jason A. Cox): the same base URL, the same
``X-Tesla-User-Agent`` header, a refresh-and-retry on 401, and Tesla's own
``error`` fields in error messages.

Tokens are data: the client starts from an :class:`OwnerToken` and tells the
caller about each refreshed one through ``on_token_update`` so it can be
saved. Nothing here logs a token, an email, a URL or a site ID.
"""

from __future__ import annotations

from typing import Optional

import httpx

from ._base import CloudApiBase
from .api import DEFAULT_TIMEOUT, DEFAULT_USER_AGENT, EnergySite, TokenCallback
from .auth import DEFAULT_AUTH_TIMEOUT, SSO_BASE_URL, OwnerToken, refresh_session_token

OWNER_API_BASE = "https://owner-api.teslamotors.com"
#: The X-Tesla-User-Agent TeslaPy sends.
APP_USER_AGENT = "TeslaApp/4.10.0"


class OwnerApi(CloudApiBase):
    """Requests to the Owner API with one account's token.

    ``token`` is an :class:`OwnerToken` (or a bare access token string, which
    can't be refreshed). ``sso_base_url`` is where it is refreshed: the
    ``url`` saved with it. ``on_token_update`` is told about every refreshed
    token (an async function is awaited). ``client`` must speak HTTP/2 (see
    :func:`~aiopytedapi.cloud.new_client`); it is the caller's and is never
    closed here.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        token: OwnerToken | str,
        *,
        sso_base_url: str = SSO_BASE_URL,
        base_url: str = OWNER_API_BASE,
        timeout: float = DEFAULT_TIMEOUT,
        auth_timeout: float = DEFAULT_AUTH_TIMEOUT,
        on_token_update: Optional[TokenCallback] = None,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        super().__init__(
            client,
            token,
            base_url=base_url,
            timeout=timeout,
            auth_timeout=auth_timeout,
            on_token_update=on_token_update,
            user_agent=user_agent,
        )
        self.sso_base_url = sso_base_url

    _NAME = "Owner API"

    async def _refresh_request(self, refresh_token: str) -> OwnerToken:
        return await refresh_session_token(
            self._client,
            refresh_token,
            sso_base_url=self.sso_base_url,
            timeout=self._auth_timeout,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token.access_token}",
            "X-Tesla-User-Agent": APP_USER_AGENT,
            "User-Agent": self._user_agent,
        }


__all__ = [
    "APP_USER_AGENT",
    "DEFAULT_TIMEOUT",
    "DEFAULT_USER_AGENT",
    "OWNER_API_BASE",
    "EnergySite",
    "OwnerApi",
    "TokenCallback",
]

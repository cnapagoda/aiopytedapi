"""Errors raised by the Tesla cloud side of aiopytedapi.

Every one derives from :class:`CloudError`, which derives from
:class:`aiopytedapi.exceptions.TedapiError`, so a caller can catch the
library's base class for everything. ``status`` is the HTTP status Tesla
answered with, when it answered at all.

Messages never carry tokens, passwords, email addresses or site IDs.
"""

from __future__ import annotations

from ..exceptions import TedapiError


class CloudError(TedapiError):
    """A Tesla sign-in or Owner API request failed.

    ``status`` is the HTTP status of Tesla's answer, or None when there was
    no answer (or the answer was a 2xx that could not be used)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class CloudConnectionError(CloudError):
    """Tesla's server could not be reached, or did not answer in time. Says
    nothing about the sign-in: try again later."""


class CloudBusyError(CloudError):
    """Tesla is rate limiting requests or is temporarily unavailable (HTTP 429
    or 503). Wait before trying again."""


class CloudAuthError(CloudError):
    """The sign-in is not (or no longer) accepted: the authorization code,
    refresh token or access token was refused, or there is none. Sign in
    again."""


class CloudTokenRejectedError(CloudAuthError):
    """The Owner API refused the access token with HTTP 403. Tesla does this
    for tokens whose sign-in was made in an ordinary browser, and for some
    refreshed tokens: sign in again with an app-style (PKCE) sign-in."""


class CloudTokenMissingError(CloudAuthError):
    """No saved token was found for the account (no token file, or no entry
    for that email in it)."""


class CloudSiteNotFoundError(CloudError):
    """The Tesla account has no energy site, or not the one asked for."""


class CloudCommandError(CloudError):
    """Tesla answered a settings command without accepting it (a result code
    other than 200 or 201, or an ``error`` field). ``response`` is Tesla's
    answer; it can name the site, so don't log it as it is."""

    def __init__(self, message: str, response: object = None, status: int | None = None) -> None:
        super().__init__(message, status)
        self.response = response


class CloudResponseError(CloudError):
    """Tesla's answer could not be decoded, or did not have the expected
    shape."""


__all__ = [
    "CloudAuthError",
    "CloudBusyError",
    "CloudCommandError",
    "CloudConnectionError",
    "CloudError",
    "CloudResponseError",
    "CloudSiteNotFoundError",
    "CloudTokenMissingError",
    "CloudTokenRejectedError",
]

"""HTTP client that refuses write methods against source systems.

Jira Cloud's search API is a POST that does not mutate data. Only that
documented read endpoint may use POST. Every other non-GET call is refused.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

READ_POST_PATHS = frozenset(
    {
        "/rest/api/3/search",
        "/rest/api/3/search/jql",
        "/rest/api/2/search",
    }
)


class ReadOnlyViolation(RuntimeError):
    pass


class ReadOnlyHttpClient:
    def __init__(
        self,
        token_provider: Callable[[], str] | None = None,
        transport: httpx.BaseTransport | None = None,
        retries: int = 2,
    ) -> None:
        self._token_provider = token_provider
        self._retries = retries
        self._client = httpx.Client(transport=transport, timeout=15.0)

    def close(self) -> None:
        self._client.close()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: object | None = None,
    ) -> httpx.Response:
        self._guard(method, url)
        request_headers = dict(headers or {})
        if self._token_provider is not None:
            request_headers["Authorization"] = f"Bearer {self._token_provider()}"
        attempt = 0
        while True:
            try:
                response = self._client.request(method, url, headers=request_headers, json=json)
                return response
            except httpx.TransportError:
                attempt += 1
                if attempt > self._retries:
                    logger.warning("source read failed after retries for %s", urlsplit(url).path)
                    raise

    def _guard(self, method: str, url: str) -> None:
        verb = method.upper()
        path = urlsplit(url).path.rstrip("/") or "/"
        if verb == "GET" or verb == "HEAD":
            return
        if verb == "POST" and path in READ_POST_PATHS:
            return
        raise ReadOnlyViolation(f"refusing {verb} {path}; source connectors are read-only")

"""OpenAI-compatible HTTP calls with explicit auth and status handling."""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Optional

import httpx

from .i18n import tr

Sleep = Callable[[float], Awaitable[None]]


class ApiCallError(RuntimeError):
    """A provider error that already has a message safe to show on a card."""

    def __init__(self, message: str, *, kind: str, status: int = 0) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


def normalize_api_key(api_key: str) -> str:
    key = (api_key or "").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


def openai_auth_headers(api_key: str, *, json_body: bool = False) -> dict[str, str]:
    """Bearer auth, without doubling a key that already includes the scheme."""
    headers: dict[str, str] = {}
    if json_body:
        headers["Content-Type"] = "application/json"
    key = normalize_api_key(api_key)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def explain_http_status(status: int, url: str, body: str = "") -> Optional[ApiCallError]:
    """Map auth and quota failures to a specific message. Connection loss is separate."""
    clean_url = (url or "").split("?")[0]
    if status == 401:
        return ApiCallError(
            tr(
                "The API rejected the key (HTTP 401 Unauthorized) for {url}. Check the API key on the agent and run Check connection. The server responded, so this is not a connection failure.",
                url=clean_url,
            ),
            kind="unauthorized",
            status=401,
        )
    if status == 403:
        return ApiCallError(
            tr(
                "The API refused access (HTTP 403 Forbidden) for {url}. The key may not be allowed to use this model.",
                url=clean_url,
            ),
            kind="forbidden",
            status=403,
        )
    if status == 429:
        detail = ""
        low = (body or "").lower()
        if "suspend" in low or "free" in low or "quota" in low or "limit" in low:
            detail = " " + tr("The provider reported a free-tier or quota limit.")
        return ApiCallError(
            tr(
                "The provider rate-limited this key (HTTP 429) for {url}. The free tier may be exhausted or the key suspended. Wait and retry, or use another key. The server itself is reachable.{detail}",
                url=clean_url,
                detail=detail,
            ),
            kind="rate_limited",
            status=429,
        )
    return None


def explain_connect_error(url: str, exc: BaseException) -> ApiCallError:
    return ApiCallError(
        tr(
            "Could not connect to {url}. The connection was refused or the host is down. Check the API URL and that the server is running.",
            url=(url or "").split("?")[0],
        ),
        kind="unreachable",
        status=0,
    )


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    header = (response.headers.get("retry-after") or "").strip()
    if header.isdigit():
        return min(30.0, max(0.5, float(header)))
    return min(30.0, 1.0 * (2**attempt))


async def request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    json_body: Optional[dict[str, Any]] = None,
    max_attempts: int = 4,
    sleeper: Optional[Sleep] = None,
) -> httpx.Response:
    """Retry HTTP 429 and connection failures. Never retry 401 or 403."""
    sleep = sleeper or asyncio.sleep
    last_connect: Optional[BaseException] = None
    for attempt in range(max_attempts):
        try:
            response = await client.request(method, url, headers=headers, json=json_body)
        except httpx.ConnectError as exc:
            last_connect = exc
            if attempt >= max_attempts - 1:
                raise explain_connect_error(url, exc) from exc
            await sleep(min(8.0, 0.4 * (2**attempt)))
            continue
        if response.status_code == 429 and attempt < max_attempts - 1:
            await sleep(_retry_wait(response, attempt))
            continue
        explained = explain_http_status(response.status_code, url, response.text if response.status_code >= 400 else "")
        if explained is not None:
            raise explained
        return response
    if last_connect is not None:
        raise explain_connect_error(url, last_connect)
    raise ApiCallError(tr("The API request failed."), kind="http", status=0)


async def open_stream_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    json_body: dict[str, Any],
    max_attempts: int = 4,
    sleeper: Optional[Sleep] = None,
) -> Any:
    """Open a streaming response. Retries only before any body is consumed."""
    sleep = sleeper or asyncio.sleep
    last_connect: Optional[BaseException] = None
    for attempt in range(max_attempts):
        try:
            request = client.build_request(method, url, headers=headers, json=json_body)
            response = await client.send(request, stream=True)
        except httpx.ConnectError as exc:
            last_connect = exc
            if attempt >= max_attempts - 1:
                raise explain_connect_error(url, exc) from exc
            await sleep(min(8.0, 0.4 * (2**attempt)))
            continue
        if response.status_code == 429 and attempt < max_attempts - 1:
            await response.aclose()
            await sleep(_retry_wait(response, attempt))
            continue
        if response.status_code >= 400:
            raw = (await response.aread()).decode("utf-8", errors="replace")
            await response.aclose()
            explained = explain_http_status(response.status_code, url, raw)
            if explained is not None:
                raise explained
            return _BufferedResponse(response.status_code, raw)
        return response
    if last_connect is not None:
        raise explain_connect_error(url, last_connect)
    raise ApiCallError(tr("The API request failed."), kind="http", status=0)


class _BufferedResponse:
    """A non-stream stand-in so callers can read an error body they already pulled."""

    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self._text = text

    async def aread(self) -> bytes:
        return self._text.encode("utf-8")

    async def aiter_lines(self):  # type: ignore[no-untyped-def]
        if False:
            yield ""

    async def aclose(self) -> None:
        return None

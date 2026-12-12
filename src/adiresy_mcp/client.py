"""Calls to the Adiresy API with the caller's own key.

Every tool call is one request against the caller's quota, so throttles,
usage stats and the per-key area limit stay in the API (spec E). API
errors become `ToolError`s with a sentence the model can relay.
"""

from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from .config import Settings

CLIENT_HEADER = "X-Adiresy-Client"
CLIENT_NAME = "mcp"
KEY_HEADER = "X-Adiresy-Key"
NEW_KEY_PATH = "/dashboard/keys/new"


def key_from_headers(headers) -> str | None:
    """`X-Adiresy-Key`, or `Authorization: Bearer <key>` (spec E, phase 1)."""
    if headers is None:
        return None
    key = (headers.get(KEY_HEADER) or "").strip()
    if key:
        return key
    auth = (headers.get("authorization") or "").strip()
    scheme, _, value = auth.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


def missing_key_error(settings: Settings) -> ToolError:
    return ToolError(
        "No Adiresy API key. Send it as the X-Adiresy-Key header (or Authorization: "
        "Bearer <key>), or set ADIRESY_API_KEY for a local stdio run. Create one at "
        f"{settings.site_url}{NEW_KEY_PATH}"
    )


def _error_for(response: httpx.Response, settings: Settings) -> ToolError:
    try:
        body = response.json()
    except ValueError:
        body = {}
    message = body.get("message") if isinstance(body, dict) else None
    status = response.status_code
    if status in (401, 403):
        return ToolError(
            "The Adiresy API refused this key: check it is active. "
            f"Keys are managed at {settings.site_url}{NEW_KEY_PATH}"
        )
    if status == 429:
        reason = body.get("reason") if isinstance(body, dict) else None
        code = body.get("code") if isinstance(body, dict) else None
        if code == "daily_limit":
            return ToolError(message or "This key has sent enough feedback for today.")
        if reason == "area_limit":
            return ToolError(
                "This key has looked up too many different areas today; it works again "
                "after midnight (Madagascar time)."
            )
        return ToolError("This key has used its hourly quota. Try again later.")
    if status == 404:
        return ToolError(message or "Not found.")
    if status == 400:
        if isinstance(body, dict) and body.get("field") == "within":
            return ToolError(
                f"{message or 'Unknown area.'} The area must name one place: ask the person "
                "which one they mean, or pass its pcode as area."
            )
        return ToolError(message or "The API rejected these arguments.")
    if status == 503 and message:
        return ToolError(message)
    return ToolError("The Adiresy API is unavailable right now. Try again in a moment.")


class AdiresyClient:
    """One instance per tool call: it carries that caller's key."""

    def __init__(
        self, settings: Settings, key: str, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.settings = settings
        self._http = httpx.AsyncClient(
            base_url=f"{settings.api_url}/api/v1",
            headers={KEY_HEADER: key, CLIENT_HEADER: CLIENT_NAME, "Accept": "application/json"},
            timeout=settings.timeout_s,
            transport=transport,
        )

    async def __aenter__(self) -> "AdiresyClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self._http.aclose()

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, allow_missing: bool = False
    ) -> Any:
        """The envelope's `data`. With `allow_missing`, a 404 is None."""
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            response = await self._http.get(path, params=clean)
        except httpx.HTTPError as exc:
            raise ToolError("The Adiresy API did not answer. Try again in a moment.") from exc
        return self._data(response, allow_missing)

    async def post(self, path: str, payload: dict[str, Any]) -> Any:
        """The envelope's `data` of a POST with a JSON body."""
        clean = {k: v for k, v in payload.items() if v is not None}
        try:
            response = await self._http.post(path, json=clean)
        except httpx.HTTPError as exc:
            raise ToolError("The Adiresy API did not answer. Try again in a moment.") from exc
        return self._data(response, False)

    def _data(self, response: httpx.Response, allow_missing: bool) -> Any:
        if allow_missing and response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise _error_for(response, self.settings)
        body = response.json()
        return body.get("data") if isinstance(body, dict) else body

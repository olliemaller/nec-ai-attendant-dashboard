"""Client for the attendant engine's HTTP API. The bearer token never leaves the server."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

MAX_RECORDING_BYTES = 64 * 1024 * 1024


class EngineError(Exception):
    """The engine could not be reached or returned an error."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status


class EngineClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout_s, read=max(timeout_s, 30.0)),
            transport=transport,
            follow_redirects=False,
        )

    @property
    def ws_url(self) -> str:
        if self.base_url.startswith("https://"):
            return "wss://" + self.base_url[len("https://") :] + "/api/events"
        return "ws://" + self.base_url[len("http://") :] + "/api/events"

    @property
    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            resp = await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise EngineError("The engine did not respond in time.") from exc
        except httpx.HTTPError as exc:
            raise EngineError(f"Could not reach the engine at {self.base_url}.") from exc
        if resp.status_code == 401 or resp.status_code == 403:
            raise EngineError("The engine rejected the API token.", resp.status_code)
        if resp.status_code == 404:
            raise EngineError("Not found on the engine.", 404)
        if resp.status_code >= 400:
            raise EngineError(f"The engine returned HTTP {resp.status_code}.", resp.status_code)
        return resp

    async def _json(self, method: str, path: str, **kwargs) -> Any:
        resp = await self._request(method, path, **kwargs)
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError as exc:
            raise EngineError("The engine returned a response that is not JSON.") from exc

    # --- API -------------------------------------------------------------------------
    async def status(self) -> dict:
        return await self._json("GET", "/api/status")

    async def calls(self, limit: int = 50, before: str | int | None = None) -> list[dict]:
        params: dict[str, Any] = {"limit": limit}
        if before not in (None, ""):
            params["before"] = before
        return await self._json("GET", "/api/calls", params=params) or []

    async def call(self, call_id: str | int) -> dict:
        return await self._json("GET", f"/api/calls/{quote(str(call_id), safe='')}")

    async def recording(self, call_id: str | int) -> bytes | None:
        """Fetch a recording; ``None`` if the call has none."""
        path = f"/api/calls/{quote(str(call_id), safe='')}/recording"
        try:
            async with self._client.stream("GET", path) as resp:
                if resp.status_code == 404:
                    return None
                if resp.status_code >= 400:
                    raise EngineError(f"The engine returned HTTP {resp.status_code}.", resp.status_code)
                chunks = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_RECORDING_BYTES:
                        raise EngineError("The recording is too large to serve.")
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError as exc:
            raise EngineError(f"Could not reach the engine at {self.base_url}.") from exc

    async def messages(self, status: str = "new") -> list[dict]:
        return await self._json("GET", "/api/messages", params={"status": status}) or []

    async def set_message_status(self, message_id: str | int, status: str) -> Any:
        return await self._json(
            "POST", f"/api/messages/{quote(str(message_id), safe='')}", json={"status": status}
        )

    async def get_list(self, kind: str) -> list[str]:
        return await self._json("GET", f"/api/lists/{kind}") or []

    async def put_list(self, kind: str, numbers: list[str]) -> Any:
        return await self._json("PUT", f"/api/lists/{kind}", json=numbers)

    async def settings(self) -> dict:
        return await self._json("GET", "/api/settings")

    async def update_settings(self, changes: dict) -> Any:
        return await self._json("PUT", "/api/settings", json=changes)

    async def stats(self, days: int = 30) -> dict:
        return await self._json("GET", "/api/stats", params={"days": days})

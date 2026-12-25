"""Client for the attendant engine's HTTP API. The bearer token never leaves the server."""

from __future__ import annotations

import contextlib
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
        self.timeout_s = timeout_s
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            # JSON calls are small and local: a slow engine should fail fast rather than hang a page.
            timeout=httpx.Timeout(timeout_s),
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
            detail = ""
            with contextlib.suppress(ValueError, AttributeError):
                detail = str(resp.json().get("error") or "")[:200]
            raise EngineError(detail or f"The engine returned HTTP {resp.status_code}.", resp.status_code)
        return resp

    async def _json(self, method: str, path: str, **kwargs) -> Any:
        resp = await self._request(method, path, **kwargs)
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError as exc:
            raise EngineError("The engine returned a response that is not JSON.") from exc

    async def _shaped(self, kind: type, method: str, path: str, **kwargs) -> Any:
        data = await self._json(method, path, **kwargs)
        if data is None:
            return kind()
        if not isinstance(data, kind):
            raise EngineError("The engine returned a response the dashboard did not expect.")
        return data

    # --- API -------------------------------------------------------------------------
    async def status(self) -> dict:
        return await self._shaped(dict, "GET", "/api/status")

    async def calls(self, limit: int = 50, before: str | int | None = None, said: str = "") -> list[dict]:
        params: dict[str, Any] = {"limit": limit}
        if said:
            params["said"] = said
        if before not in (None, ""):
            params["before"] = before
        return await self._shaped(list, "GET", "/api/calls", params=params)

    async def call(self, call_id: str | int) -> dict:
        return await self._shaped(dict, "GET", f"/api/calls/{quote(str(call_id), safe='')}")

    async def open_recording(
        self, call_id: str | int, byte_range: str | None = None
    ) -> httpx.Response | None:
        """Start streaming a recording; ``None`` if the call has none. The caller must close it."""
        path = f"/api/calls/{quote(str(call_id), safe='')}/recording"
        headers = {"Accept": "audio/wav"}
        if byte_range:
            headers["Range"] = byte_range
        request = self._client.build_request(
            "GET",
            path,
            headers=headers,
            timeout=httpx.Timeout(self.timeout_s, read=max(self.timeout_s, 30.0)),
        )
        try:
            resp = await self._client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise EngineError("The engine did not respond in time.") from exc
        except httpx.HTTPError as exc:
            raise EngineError(f"Could not reach the engine at {self.base_url}.") from exc
        if resp.status_code == 404:
            await resp.aclose()
            return None
        if resp.status_code >= 400 and resp.status_code != 416:
            await resp.aclose()
            raise EngineError(f"The engine returned HTTP {resp.status_code}.", resp.status_code)
        return resp

    async def recording(self, call_id: str | int) -> bytes | None:
        """Fetch a whole recording; ``None`` if the call has none."""
        resp = await self.open_recording(call_id)
        if resp is None:
            return None
        try:
            return await read_capped(resp)
        finally:
            await resp.aclose()

    async def messages(self, status: str = "new") -> list[dict]:
        return await self._shaped(list, "GET", "/api/messages", params={"status": status})

    async def set_message_status(self, message_id: str | int, status: str) -> Any:
        return await self._json(
            "POST", f"/api/messages/{quote(str(message_id), safe='')}", json={"status": status}
        )

    async def get_list(self, kind: str) -> list[str]:
        return await self._shaped(list, "GET", f"/api/lists/{kind}")

    async def put_list(self, kind: str, numbers: list[str]) -> Any:
        return await self._json("PUT", f"/api/lists/{kind}", json=numbers)

    async def put_contacts(self, contacts: list[dict[str, str]]) -> Any:
        return await self._json("PUT", "/api/contacts", json=contacts)

    async def settings(self) -> dict:
        return await self._shaped(dict, "GET", "/api/settings")

    async def update_settings(self, changes: dict) -> Any:
        return await self._json("PUT", "/api/settings", json=changes)

    async def stats(self, days: int = 30) -> dict:
        return await self._shaped(dict, "GET", "/api/stats", params={"days": days})

    # Updates: the engine is the only thing that ever contacts the internet, and only when asked.
    async def _updates(self, method: str, body: dict | None = None) -> Any:
        last: EngineError | None = None
        for path in ("/api/v1/updates", "/api/updates"):
            try:
                if method == "POST":
                    # The engine checks each source with a 6 s timeout; allow for all of them.
                    return await self._json(method, path + "/check", json=body or {}, timeout=45.0)
                return await self._json(method, path)
            except EngineError as exc:
                if exc.status not in (404, 405):
                    raise
                last = exc
        raise UpdatesUnsupported() from last

    async def updates(self) -> Any:
        """The engine's last cached update check (contacts nothing)."""
        return await self._updates("GET")

    async def check_updates(self, dashboard_version: str | None = None) -> Any:
        """Ask the engine to check for updates now (the one outside request, on demand)."""
        return await self._updates(
            "POST", {"dashboard_version": dashboard_version} if dashboard_version else {}
        )

    # Other homes, restart, and installing updates (the engine asks its root updater to do the install).
    async def homes(self) -> list:
        return await self._shaped(list, "GET", "/api/v1/homes")

    async def set_home_token(self, key: str, token: str | None) -> Any:
        return await self._json("PUT", f"/api/v1/homes/{quote(key, safe='')}/token", json={"token": token})

    async def restart(self) -> Any:
        return await self._json("POST", "/api/v1/restart")

    async def health(self) -> dict:
        return await self._shaped(dict, "GET", "/api/v1/health")

    async def install_status(self) -> dict:
        return await self._shaped(dict, "GET", "/api/v1/updates/install")

    async def install(self, component: str, version: str) -> Any:
        return await self._json(
            "POST", "/api/v1/updates/install", json={"component": component, "version": version}
        )

    # Voice ID: the engine keeps the voiceprints and PINs; the dashboard only asks it to act.
    async def voice(self) -> dict:
        return await self._shaped(dict, "GET", "/api/v1/voice")

    async def voice_enrol(self, person: str) -> Any:
        return await self._json("POST", "/api/v1/voice/enrol", json={"person": person})

    async def voice_cancel(self) -> Any:
        return await self._json("DELETE", "/api/v1/voice/enrol")

    async def voice_forget(self, person: str) -> Any:
        return await self._json("DELETE", f"/api/v1/voice/people/{quote(person, safe='')}")

    async def voice_pin(self, person: str, pin: str | None) -> Any:
        return await self._json(
            "PUT", f"/api/v1/voice/people/{quote(person, safe='')}/pin", json={"pin": pin}
        )

    async def voice_unlock(self, person: str) -> Any:
        return await self._json("DELETE", f"/api/v1/voice/people/{quote(person, safe='')}/lockout")

    # Security log and phone approval (engine 0.12.1+).
    async def security(
        self, limit: int = 50, before: int | None = None, kind: str = "", person: str = ""
    ) -> list[dict]:
        params: dict[str, Any] = {"limit": limit}
        for key, value in (("before", before), ("kind", kind), ("person", person)):
            if value:
                params[key] = value
        return await self._shaped(list, "GET", "/api/v1/security", params=params)

    async def approval_services(self) -> dict:
        return await self._shaped(dict, "GET", "/api/v1/approval/services")

    async def approval_test(self, person: str) -> dict:
        # The engine waits for the tap: up to approval_timeout (at most 120 s).
        return await self._shaped(dict, "POST", "/api/v1/approval/test", json={"person": person}, timeout=135)

    # Learning between calls (engine 0.4+): caller notes and the household's rules.
    async def learning_callers(self) -> list[dict]:
        return await self._shaped(list, "GET", "/api/v1/learning/callers")

    async def set_caller_note(self, number: str, name: str, note: str) -> Any:
        return await self._json(
            "PUT", f"/api/v1/learning/callers/{quote(number, safe='')}", json={"name": name, "note": note}
        )

    async def forget_caller(self, number: str) -> Any:
        return await self._json("DELETE", f"/api/v1/learning/callers/{quote(number, safe='')}")

    async def lessons(self) -> list[dict]:
        return await self._shaped(list, "GET", "/api/v1/learning/lessons")

    async def add_lesson(self, text: str) -> Any:
        return await self._json("POST", "/api/v1/learning/lessons", json={"text": text})

    async def update_lesson(self, lesson_id: int, **changes: Any) -> Any:
        return await self._json("PUT", f"/api/v1/learning/lessons/{int(lesson_id)}", json=changes)

    async def delete_lesson(self, lesson_id: int) -> Any:
        return await self._json("DELETE", f"/api/v1/learning/lessons/{int(lesson_id)}")

    async def review_lessons(self) -> Any:
        return await self._json("POST", "/api/v1/learning/review", timeout=180)

    # Test calls (engine 0.5+): a scripted caller played through the whole call path, nothing done for real.
    async def test_call_scripts(self) -> dict:
        return await self._shaped(dict, "GET", "/api/v1/test-call/scripts")

    async def test_call(self, **body: Any) -> dict:
        return await self._shaped(dict, "POST", "/api/v1/test-call", json=body, timeout=420)


class UpdatesUnsupported(EngineError):
    def __init__(self):
        super().__init__(
            "Not supported by this engine version, or update checks are turned off on the engine.", 404
        )


async def read_capped(resp: httpx.Response) -> bytes:
    chunks = []
    total = 0
    try:
        async for chunk in resp.aiter_bytes():
            total += len(chunk)
            if total > MAX_RECORDING_BYTES:
                raise EngineError("The recording is too large to serve.")
            chunks.append(chunk)
    except httpx.HTTPError as exc:
        raise EngineError("The engine stopped sending the recording.") from exc
    return b"".join(chunks)

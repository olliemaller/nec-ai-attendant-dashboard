"""FastAPI application: pages, auth, CSRF and the engine proxy."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
import websockets
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.websockets import WebSocketDisconnect

from . import __version__
from .charts import bar_chart, line_chart
from .config import Settings
from .engine import EngineClient, EngineError
from .formatting import OUTCOME_LABELS, make_filters, normalise_number
from .security import (
    LOGIN_CSRF_COOKIE,
    SESSION_COOKIE,
    LoginRateLimiter,
    Session,
    SessionManager,
    check_login,
    csrf_matches,
)

log = logging.getLogger("dashboard")

HERE = Path(__file__).parent
LIST_KINDS = ("allow", "block")
MESSAGE_FILTERS = ("new", "done", "all")
STATS_RANGES = (7, 30, 90)
VOICE_SUGGESTIONS = (
    "en_GB-alba-medium",
    "en_GB-jenny_dioco-medium",
    "en_GB-northern_english_male-medium",
    "en_US-amy-medium",
)
NOTICES = {
    "saved": "Settings saved.",
    "list-saved": "List updated.",
    "marked": "Message updated.",
    "logged-out": "You have been signed out.",
    "expired": "Please sign in to continue.",
}
CALL_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


class NotAuthenticated(Exception):
    pass


class CSRFFailed(Exception):
    pass


def create_app(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    engine = EngineClient(
        settings.engine_url, settings.engine_token, settings.engine_timeout_s, transport=transport
    )
    sessions = SessionManager(settings.secret_key, settings.session_hours * 3600, settings.password_hash)
    limiter = LoginRateLimiter(
        settings.login_attempts, settings.login_window_s, settings.login_global_attempts
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.secret_key_generated:
            log.warning("server.secret_key is not set; using a random key, so sessions end on restart")
        yield
        await engine.aclose()

    app = FastAPI(
        title="NEC AI attendant dashboard",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessions = sessions
    app.state.limiter = limiter

    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.filters.update(make_filters(settings.tz))
    templates.env.globals.update(version=__version__, outcome_labels=OUTCOME_LABELS)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    # --- helpers -------------------------------------------------------------------
    def current_session(request: Request) -> Session | None:
        return sessions.load(request.cookies.get(SESSION_COOKIE))

    def require_session(request: Request) -> Session:
        session = current_session(request)
        if session is None:
            raise NotAuthenticated()
        return session

    def same_origin(request_like) -> bool:
        origin = request_like.headers.get("origin")
        if not origin:
            return True  # Same-origin form posts from some browsers omit it; CSRF token still applies.
        host = request_like.headers.get("host", "")
        return urlparse(origin).netloc == host

    async def require_csrf(request: Request) -> tuple[Session, dict]:
        session = require_session(request)
        form = dict(await request.form())
        submitted = request.headers.get("x-csrf-token") or form.get("csrf_token")
        if not same_origin(request) or not csrf_matches(session, submitted):
            raise CSRFFailed()
        return session, form

    def theme(request: Request) -> str:
        value = request.cookies.get("nad_theme", "auto")
        return value if value in {"light", "dark", "auto"} else "auto"

    def render(request: Request, name: str, session: Session | None, status_code=200, **ctx):
        notice = NOTICES.get(request.query_params.get("ok", ""))
        context = {
            "request": request,
            "session": session,
            "csrf_token": session.csrf if session else "",
            "theme": theme(request),
            "notice": notice,
            "path": request.url.path,
            **ctx,
        }
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    def redirect(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    async def try_status() -> dict | None:
        try:
            return await engine.status()
        except EngineError:
            return None

    def valid_id(value: str) -> str:
        if not CALL_ID_RE.match(value):
            raise EngineError("Not found on the engine.", 404)
        return value

    # --- error handling and headers ------------------------------------------------
    @app.exception_handler(NotAuthenticated)
    async def _not_auth(request: Request, _exc: NotAuthenticated):
        if request.url.path.startswith("/api/") or request.headers.get("x-requested-with"):
            return JSONResponse({"error": "not signed in"}, status_code=401)
        nxt = request.url.path
        if request.url.query:
            nxt += "?" + request.url.query
        return redirect("/login?" + urlencode({"next": nxt, "ok": "expired"}))

    @app.exception_handler(CSRFFailed)
    async def _csrf(request: Request, _exc: CSRFFailed):
        return render(
            request,
            "error.html",
            current_session(request),
            status_code=403,
            title="Request blocked",
            message="The form had expired or did not come from this dashboard. Reload the page "
            "and try again.",
        )

    @app.exception_handler(EngineError)
    async def _engine(request: Request, exc: EngineError):
        code = 404 if exc.status == 404 else 502
        return render(
            request,
            "error.html",
            current_session(request),
            status_code=code,
            title="Not found" if code == 404 else "Engine unavailable",
            message=exc.message,
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self'; "
            "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
            "form-action 'self'",
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if not request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # --- auth ----------------------------------------------------------------------
    def safe_next(value: str | None) -> str:
        if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
            return value
        return "/live"

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"ok": True}

    @app.get("/login", response_class=HTMLResponse)
    async def login_form(request: Request):
        if current_session(request):
            return redirect(safe_next(request.query_params.get("next")))
        cookie, token = sessions.issue_login_token()
        resp = render(
            request,
            "login.html",
            None,
            login_token=token,
            next=safe_next(request.query_params.get("next")),
        )
        resp.set_cookie(
            LOGIN_CSRF_COOKIE,
            cookie,
            max_age=3600,
            httponly=True,
            samesite="strict",
            secure=settings.cookie_secure,
            path="/login",
        )
        return resp

    @app.post("/login")
    async def login_submit(request: Request):
        client = request.client.host if request.client else "unknown"
        form = await request.form()
        nxt = safe_next(str(form.get("next", "")))

        def fail(message: str, status_code: int, headers: dict | None = None):
            cookie, token = sessions.issue_login_token()
            resp = render(
                request,
                "login.html",
                None,
                status_code=status_code,
                login_token=token,
                next=nxt,
                error=message,
                username=str(form.get("username", ""))[:64],
            )
            resp.set_cookie(
                LOGIN_CSRF_COOKIE,
                cookie,
                max_age=3600,
                httponly=True,
                samesite="strict",
                secure=settings.cookie_secure,
                path="/login",
            )
            for key, value in (headers or {}).items():
                resp.headers[key] = value
            return resp

        wait = limiter.retry_after(client)
        if wait:
            minutes = max(1, round(wait / 60))
            return fail(
                f"Too many failed sign-ins. Try again in about {minutes} minute"
                f"{'s' if minutes != 1 else ''}.",
                429,
                {"Retry-After": str(wait)},
            )
        if not same_origin(request) or not sessions.check_login_token(
            request.cookies.get(LOGIN_CSRF_COOKIE), str(form.get("csrf_token", ""))
        ):
            return fail("The sign-in form had expired. Please try again.", 403)
        username = str(form.get("username", ""))[:256]
        password = str(form.get("password", ""))[:1024]
        ok = await asyncio.to_thread(check_login, settings, username, password)
        if not ok:
            limiter.record_failure(client)
            log.warning("failed sign-in for %r from %s", username[:64], client)
            return fail("Incorrect username or password.", 401)
        limiter.record_success(client)
        cookie, _session = sessions.issue(settings.username)
        resp = redirect(nxt)
        resp.set_cookie(
            SESSION_COOKIE,
            cookie,
            max_age=int(settings.session_hours * 3600),
            httponly=True,
            samesite="strict",
            secure=settings.cookie_secure,
            path="/",
        )
        resp.delete_cookie(LOGIN_CSRF_COOKIE, path="/login")
        log.info("signed in from %s", client)
        return resp

    @app.post("/logout")
    async def logout(request: Request):
        await require_csrf(request)
        resp = redirect("/login?ok=logged-out")
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    # --- pages ---------------------------------------------------------------------
    @app.get("/")
    async def index(request: Request):
        require_session(request)
        return redirect("/live")

    @app.get("/live", response_class=HTMLResponse)
    async def live(request: Request):
        session = require_session(request)
        status = await try_status()
        active = None
        recent: list[dict] = []
        try:
            recent = await engine.calls(limit=6)
            open_call = next((c for c in recent if not c.get("ended_at")), None)
            if open_call is not None:
                active = await engine.call(open_call["id"])
        except EngineError:
            pass
        return render(
            request,
            "live.html",
            session,
            status=status,
            active=active,
            recent=[c for c in recent if c.get("ended_at")][:5],
        )

    @app.get("/calls", response_class=HTMLResponse)
    async def calls(request: Request):
        session = require_session(request)
        q = request.query_params
        query = q.get("q", "").strip()[:64]
        mode = q.get("mode", "")
        outcome = q.get("outcome", "")
        before = q.get("before", "")
        try:
            min_s = max(0, int(q.get("min_s") or 0))
        except ValueError:
            min_s = 0
        if before and not CALL_ID_RE.match(before):
            before = ""
        page_size = 200
        rows = await engine.calls(limit=page_size, before=before or None)
        older = rows[-1]["id"] if len(rows) >= page_size else None

        def keep(c: dict) -> bool:
            if mode and c.get("mode") != mode:
                return False
            if outcome and c.get("outcome") != outcome:
                return False
            if min_s and (c.get("duration_s") or 0) < min_s:
                return False
            if query:
                hay = " ".join(str(c.get(k) or "") for k in ("caller", "caller_name", "target")).lower()
                digits = re.sub(r"\D", "", query)
                if query.lower() not in hay and not (digits and digits in hay.replace(" ", "")):
                    return False
            return True

        filtered = [c for c in rows if keep(c)]
        filters = {"q": query, "mode": mode, "outcome": outcome, "min_s": min_s or ""}
        older_url = None
        if older is not None:
            older_url = "/calls?" + urlencode({**{k: v for k, v in filters.items() if v}, "before": older})
        return render(
            request,
            "calls.html",
            session,
            calls=filtered,
            total=len(rows),
            filters=filters,
            older_url=older_url,
            before=before,
        )

    @app.get("/calls/{call_id}", response_class=HTMLResponse)
    async def call_detail(request: Request, call_id: str):
        session = require_session(request)
        call = await engine.call(valid_id(call_id))
        turns = call.get("turns") or []
        messages = []
        with contextlib.suppress(EngineError):
            messages = [m for m in await engine.messages("all") if str(m.get("call_id")) == str(call_id)]
        timed = [t for t in turns if t.get("role") == "attendant" and t.get("first_words_ms")]
        summary = {
            "turns": sum(1 for t in turns if t.get("role") in ("caller", "attendant")),
            "tools": sum(1 for t in turns if t.get("role") == "tool"),
            "avg_first_words": (sum(t["first_words_ms"] for t in timed) / len(timed) if timed else None),
        }
        return render(
            request,
            "call_detail.html",
            session,
            call=call,
            turns=turns,
            summary=summary,
            messages=messages,
        )

    @app.get("/calls/{call_id}/recording")
    async def recording(request: Request, call_id: str):
        require_session(request)
        data = await engine.recording(valid_id(call_id))
        if data is None:
            return Response("No recording for this call.", status_code=404, media_type="text/plain")
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
        if request.query_params.get("download"):
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", call_id)
            headers["Content-Disposition"] = f'attachment; filename="call-{safe}.wav"'
        size = len(data)
        rng = request.headers.get("range", "")
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
                end = size - 1
            end = min(end, size - 1)
            if start > end or start >= size:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            return Response(data[start : end + 1], status_code=206, media_type="audio/wav", headers=headers)
        return Response(data, media_type="audio/wav", headers=headers)

    @app.get("/messages", response_class=HTMLResponse)
    async def messages(request: Request):
        session = require_session(request)
        status = request.query_params.get("status", "new")
        if status not in MESSAGE_FILTERS:
            status = "new"
        items = await engine.messages(status)
        counts = {}
        with contextlib.suppress(EngineError):
            everything = items if status == "all" else await engine.messages("all")
            counts = {
                "new": sum(1 for m in everything if m.get("status") == "new"),
                "done": sum(1 for m in everything if m.get("status") == "done"),
                "all": len(everything),
            }
        return render(request, "messages.html", session, messages=items, status=status, counts=counts)

    @app.post("/messages/{message_id}")
    async def message_update(request: Request, message_id: str):
        _session, form = await require_csrf(request)
        new_status = form.get("status")
        if new_status not in ("new", "done"):
            return Response("Invalid status.", status_code=400, media_type="text/plain")
        await engine.set_message_status(valid_id(message_id), new_status)
        back = form.get("back", "")
        if not (isinstance(back, str) and back.startswith("/") and not back.startswith("//")):
            back = "/messages"
        sep = "&" if "?" in back else "?"
        return redirect(f"{back}{sep}ok=marked")

    @app.get("/lists", response_class=HTMLResponse)
    async def lists(request: Request):
        session = require_session(request)
        data = {kind: await engine.get_list(kind) for kind in LIST_KINDS}
        return render(request, "lists.html", session, lists=data, errors={})

    @app.post("/lists/{kind}")
    async def list_update(request: Request, kind: str):
        session, form = await require_csrf(request)
        if kind not in LIST_KINDS:
            return Response("Unknown list.", status_code=404, media_type="text/plain")
        action = form.get("action")
        current = await engine.get_list(kind)
        error = None
        if action == "add":
            number = normalise_number(str(form.get("number", "")))
            if number is None:
                error = "Enter a phone number of 3 to 15 digits."
            elif number not in current:
                current = [*current, number]
        elif action == "remove":
            target = str(form.get("number", ""))
            current = [n for n in current if n != target]
        elif action == "replace":
            lines = [ln for ln in str(form.get("numbers", "")).splitlines() if ln.strip()]
            parsed = [normalise_number(ln) for ln in lines]
            bad = [ln.strip() for ln, p in zip(lines, parsed, strict=True) if p is None]
            if bad:
                error = "Not valid phone numbers: " + ", ".join(bad[:5])
            elif len(parsed) > 1000:
                error = "Lists are limited to 1,000 numbers."
            else:
                current = list(dict.fromkeys(p for p in parsed if p))
        else:
            error = "Unknown action."
        if error:
            data = {k: await engine.get_list(k) for k in LIST_KINDS}
            return render(request, "lists.html", session, status_code=400, lists=data, errors={kind: error})
        await engine.put_list(kind, current)
        return redirect(f"/lists?ok=list-saved#{kind}")

    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        session = require_session(request)
        current = await engine.settings()
        return render(request, "settings.html", session, s=current, errors={}, voices=VOICE_SUGGESTIONS)

    @app.post("/settings")
    async def settings_save(request: Request):
        session, form = await require_csrf(request)
        current = await engine.settings()
        changes, errors = parse_settings_form(form)
        if errors:
            # Re-show what was typed, so the user can correct it.
            merged = {**current, **changes, **{k: form.get(k, "") for k in errors}}
            return render(
                request,
                "settings.html",
                session,
                status_code=400,
                s=merged,
                errors=errors,
                voices=VOICE_SUGGESTIONS,
            )
        diff = {k: v for k, v in changes.items() if current.get(k) != v}
        if diff:
            await engine.update_settings(diff)
            log.info("settings changed: %s", ", ".join(sorted(diff)))
        return redirect("/settings?ok=saved")

    @app.get("/stats", response_class=HTMLResponse)
    async def stats(request: Request):
        session = require_session(request)
        try:
            days = int(request.query_params.get("days", 30))
        except ValueError:
            days = 30
        if days not in STATS_RANGES:
            days = 30
        data = await engine.stats(days)
        per_day = data.get("per_day") or []
        totals = {k: sum(int(d.get(k) or 0) for d in per_day) for k in ("calls", "messages", "transfers")}
        return render(
            request,
            "stats.html",
            session,
            data=data,
            per_day=per_day,
            totals=totals,
            days=days,
            ranges=STATS_RANGES,
            calls_chart=bar_chart(per_day, "calls", "Calls"),
            outcomes_chart=line_chart(per_day, [("messages", "Messages"), ("transfers", "Transfers")]),
        )

    @app.get("/health", response_class=HTMLResponse)
    async def health(request: Request):
        session = require_session(request)
        status = None
        error = None
        try:
            status = await engine.status()
        except EngineError as exc:
            error = exc.message
        return render(
            request,
            "health.html",
            session,
            status=status,
            error=error,
            engine_url=settings.engine_url,
        )

    @app.get("/api/status")
    async def status_json(request: Request):
        """Small JSON endpoint for the header pill and Live page refreshes."""
        require_session(request)
        status = await try_status()
        if status is None:
            return JSONResponse({"ok": False}, status_code=502)
        return {"ok": True, **status}

    @app.post("/theme")
    async def set_theme(request: Request):
        await require_csrf(request)
        form = await request.form()
        value = form.get("theme", "auto")
        if value not in {"light", "dark", "auto"}:
            value = "auto"
        back = request.headers.get("referer") or "/live"
        resp = redirect(safe_next(urlparse(back).path or "/live"))
        resp.set_cookie(
            "nad_theme",
            str(value),
            max_age=365 * 86400,
            samesite="strict",
            secure=settings.cookie_secure,
            path="/",
        )
        return resp

    # --- live events -----------------------------------------------------------------
    @app.websocket("/ws/events")
    async def ws_events(ws: WebSocket):
        session = sessions.load(ws.cookies.get(SESSION_COOKIE))
        if session is None or not same_origin(ws):
            await ws.close(code=4401)
            return
        await ws.accept()
        try:
            async with websockets.connect(
                engine.ws_url,
                additional_headers=engine.auth_headers,
                open_timeout=settings.engine_timeout_s,
                max_size=2**20,
            ) as upstream:
                await ws.send_text(json.dumps({"type": "connected", "data": {}}))

                async def pump_up():
                    async for message in upstream:
                        text = message if isinstance(message, str) else message.decode()
                        await ws.send_text(text)

                async def pump_down():
                    while True:
                        await ws.receive_text()  # ignore input; raises on disconnect

                tasks = [asyncio.create_task(pump_up()), asyncio.create_task(pump_down())]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                for task in pending:
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
                for task in done:
                    exc = task.exception()
                    if exc and not isinstance(exc, WebSocketDisconnect):
                        raise exc
        except WebSocketDisconnect:
            return
        except (TimeoutError, OSError, websockets.WebSocketException) as exc:
            log.info("live events upstream closed: %s", exc)
            with contextlib.suppress(Exception):
                await ws.send_text(
                    json.dumps({"type": "error", "data": {"message": "Lost connection to the engine."}})
                )
        with contextlib.suppress(Exception):
            await ws.close(code=1011)

    return app


def _as_bool(form: dict, key: str) -> bool:
    return str(form.get(key, "")).lower() in {"on", "true", "1", "yes"}


def parse_settings_form(form: dict[str, Any]) -> tuple[dict, dict]:
    """Validate the settings form. Returns (changes, errors)."""
    changes: dict[str, Any] = {
        "answering_outside": _as_bool(form, "answering_outside"),
        "record_calls": _as_bool(form, "record_calls"),
    }
    errors: dict[str, str] = {}
    voice = str(form.get("voice", "")).strip()
    if not voice or len(voice) > 100 or not re.fullmatch(r"[A-Za-z0-9_.:/ -]+", voice):
        errors["voice"] = "Enter a voice name (letters, numbers, - _ . : /)."
    else:
        changes["voice"] = voice

    def number(key: str, kind, lo, hi, label: str):
        raw = str(form.get(key, "")).strip()
        try:
            value = kind(raw)
        except ValueError:
            errors[key] = f"{label} must be a number."
            return
        if not (lo <= value <= hi):
            errors[key] = f"{label} must be between {lo:g} and {hi:g}."
            return
        changes[key] = value

    number("barge_rms", int, 0, 32767, "Barge-in level")
    number("barge_echo_factor", float, 0.0, 10.0, "Echo factor")
    number("max_call_seconds", int, 30, 3600, "Maximum call length")
    return changes, errors

"""FastAPI application: pages, auth, CSRF and the engine proxy."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
import websockets
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.websockets import WebSocketDisconnect

from . import __version__, model
from .charts import bar_chart, line_chart
from .config import Settings
from .contacts import Contacts, number_key
from .engine import EngineClient, EngineError, UpdatesUnsupported, read_capped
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
PAGE_SIZE = 50
ENGINE_BATCH = 500  # the engine's largest page
SEARCH_SCAN = 2000  # calls looked through per search page
STATS_SCAN = 5000  # calls looked through for the stats breakdowns
# Kokoro v1.0 voices (the engine's TTS). The engine accepts any name shaped like these.
VOICE_SUGGESTIONS = (
    "af_heart",
    "af_aoede",
    "af_kore",
    "af_bella",
    "af_nicole",
    "af_sarah",
    "am_michael",
    "am_adam",
    "bf_emma",
    "bf_isabella",
    "bf_alice",
    "bm_george",
    "bm_lewis",
    "bm_daniel",
)
VOICE_RE = re.compile(r"[a-z]{2}_[a-z0-9]{1,20}")
TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
NOTICES = {
    "saved": "Settings saved.",
    "list-saved": "List updated.",
    "contact-saved": "Contacts updated.",
    "marked": "Message updated.",
    "all-done": "All messages marked done.",
    "answering-on": "The attendant is answering the outside line.",
    "answering-off": "The attendant has stopped answering the outside line.",
    "logged-out": "You have been signed out.",
    "checked": "Checked for updates.",
    "expired": "Please sign in to continue.",
    "enrol-armed": "Voice ID set-up is waiting for the call.",
    "enrol-cancelled": "Voice ID set-up cancelled.",
    "pin-saved": "PIN saved.",
    "pin-removed": "PIN removed.",
    "voice-forgotten": "Voice ID deleted.",
}
PIN_RE = re.compile(r"^\d{4,6}$")
PERSON_RE = re.compile(r"^[^\x00-\x1f/\\]{1,60}$")
# The engine's own rule for call ids (Asterisk UNIQUEIDs such as 1764999999.12).
CALL_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$")
MESSAGE_ID_RE = re.compile(r"^\d{1,18}$")
_UNSAFE_URL_CHARS = re.compile(r"[\x00-\x20\\\x7f]")


class NotAuthenticated(Exception):
    pass


class CSRFFailed(Exception):
    pass


def safe_path(value: Any, default: str = "/live") -> str:
    """A same-site path for redirects: rejects //host, backslashes and control characters."""
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
        return default
    if _UNSAFE_URL_CHARS.search(value) or len(value) > 512:
        return default
    return value


def with_notice(path: str, notice: str) -> str:
    base, _, frag = path.partition("#")
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}ok={notice}" + (f"#{frag}" if frag else "")


def create_app(
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    contacts: Contacts | None = None,
) -> FastAPI:
    engine = EngineClient(
        settings.engine_url, settings.engine_token, settings.engine_timeout_s, transport=transport
    )
    sessions = SessionManager(settings.secret_key, settings.session_hours * 3600, settings.password_hash)
    limiter = LoginRateLimiter(
        settings.login_attempts, settings.login_window_s, settings.login_global_attempts
    )
    book = contacts if contacts is not None else Contacts(settings.data_dir or None)
    tz = settings.tz

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.secret_key_generated:
            log.warning("server.secret_key is not set; using a random key, so sessions end on restart")
        if not book.writable:
            log.info("contacts are read-only: set server.data_dir to a writable folder to edit them")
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
    app.state.contacts = book

    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.filters.update(make_filters(tz))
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
        if not same_origin(request) or not csrf_matches(session, str(submitted or "")):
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
            "contacts_writable": book.writable,
            **ctx,
        }
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    def redirect(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    async def try_status() -> dict | None:
        try:
            return model.status(await engine.status())
        except EngineError:
            return None

    def valid_id(value: str) -> str:
        if not CALL_ID_RE.match(value) or ".." in value:
            raise EngineError("Not found on the engine.", 404)
        return value

    def with_names(calls: list[dict]) -> list[dict]:
        """Attach the household's contact name for each caller (and transfer target)."""
        names = book.names()
        for c in calls:
            c["contact"] = names.get(number_key(c.get("caller"))) if c.get("caller") else None
        return calls

    async def fetch_calls(limit: int, before: str | None = None) -> list[dict]:
        return with_names(model.calls(await engine.calls(limit=limit, before=before or None)))

    async def new_message_count() -> int | None:
        try:
            return len(model.messages(await engine.messages("new")))
        except EngineError:
            return None

    # --- error handling and headers ------------------------------------------------
    @app.exception_handler(NotAuthenticated)
    async def _not_auth(request: Request, _exc: NotAuthenticated):
        if request.url.path.startswith("/api/") or request.headers.get("x-requested-with"):
            return JSONResponse({"error": "not signed in"}, status_code=401)
        nxt = request.url.path if request.method == "GET" else "/live"
        if request.method == "GET" and request.url.query:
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
            retry=retry_url(request),
        )

    def retry_url(request: Request) -> str:
        if request.method == "GET":
            return request.url.path + (f"?{request.url.query}" if request.url.query else "")
        referer = urlparse(request.headers.get("referer", ""))
        if referer.netloc and referer.netloc != request.headers.get("host"):
            return "/live"
        return safe_path(referer.path + (f"?{referer.query}" if referer.query else ""))

    @app.exception_handler(EngineError)
    async def _engine(request: Request, exc: EngineError):
        if request.url.path.startswith("/api/") or request.headers.get("x-requested-with"):
            return JSONResponse({"ok": False, "error": exc.message}, status_code=502)
        code = 404 if exc.status == 404 else 502
        return render(
            request,
            "error.html",
            current_session(request),
            status_code=code,
            title="Not found" if code == 404 else "Engine unavailable",
            message=exc.message,
            retry=retry_url(request),
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self'; "
            "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
            "form-action 'self'; object-src 'none'",
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if not request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    def set_session_cookie(resp: Response, cookie: str) -> None:
        # Lax (not Strict) so a link from a notification or another app opens the dashboard
        # signed in. Cross-site POSTs still carry no cookie, and every POST needs a CSRF token.
        resp.set_cookie(
            SESSION_COOKIE,
            cookie,
            max_age=int(settings.session_hours * 3600),
            httponly=True,
            samesite="lax",
            secure=settings.cookie_secure,
            path="/",
        )

    def set_login_cookie(resp: Response, cookie: str) -> None:
        resp.set_cookie(
            LOGIN_CSRF_COOKIE,
            cookie,
            max_age=3600,
            httponly=True,
            samesite="strict",
            secure=settings.cookie_secure,
            path="/login",
        )

    # --- auth ----------------------------------------------------------------------
    def safe_next(value: str | None) -> str:
        return safe_path(value, "/live")

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    async def healthz():
        return {"ok": True}

    @app.api_route("/login", methods=["GET", "HEAD"], response_class=HTMLResponse)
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
        set_login_cookie(resp, cookie)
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
            set_login_cookie(resp, cookie)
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
        set_session_cookie(resp, cookie)
        resp.delete_cookie(LOGIN_CSRF_COOKIE, path="/login")
        log.info("signed in from %s", client)
        return resp

    @app.post("/logout")
    async def logout(request: Request):
        session, _form = await require_csrf(request)
        sessions.revoke(session)
        resp = redirect("/login?ok=logged-out")
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    # --- live ----------------------------------------------------------------------
    async def live_state() -> dict[str, Any]:
        """Everything the Live page shows, for the first render and for refreshes."""
        status = await try_status()
        active = None
        recent: list[dict] = []
        ok = True
        try:
            recent = await fetch_calls(8)
            open_call = next((c for c in recent if c["in_progress"]), None)
            if open_call is not None:
                active = model.call(await engine.call(open_call["id"]))
                if active is not None:
                    with_names([active])
        except EngineError:
            ok = False
        return {
            "status": status,
            "active": active,
            "recent": [c for c in recent if not c["in_progress"]][:6],
            "engine_ok": ok and status is not None,
        }

    @app.get("/")
    async def index(request: Request):
        require_session(request)
        return redirect("/live")

    @app.get("/live", response_class=HTMLResponse)
    async def live(request: Request):
        session = require_session(request)
        state = await live_state()
        return render(request, "live.html", session, **state)

    @app.get("/api/live")
    async def live_json(request: Request):
        """The Live page's refresh: tiles, the call in progress and the recent calls (as HTML)."""
        session = require_session(request)
        state = await live_state()
        recent_html = templates.get_template("_recent.html").render(recent=state["recent"])
        status = state["status"]
        active = state["active"]
        if active is not None:
            active = {**active, "turns": active.get("turns", [])[-300:]}
        return {
            "ok": state["engine_ok"],
            "status": status,
            "last_call": templates.env.filters["datetime"](status["last_call_at"]) if status else "—",
            "active": active,
            "recent_html": recent_html,
            "new_messages": await new_message_count(),
            "csrf": session.csrf,
        }

    @app.post("/answering")
    async def answering(request: Request):
        """One-tap switch for answering the outside line (from the Live page)."""
        _session, form = await require_csrf(request)
        value = str(form.get("value", "")) == "on"
        await engine.update_settings({"answering_outside": value})
        log.info("answering outside line turned %s", "on" if value else "off")
        return redirect(
            with_notice(safe_path(form.get("back"), "/live"), f"answering-{'on' if value else 'off'}")
        )

    # --- calls -----------------------------------------------------------------------
    @app.get("/calls", response_class=HTMLResponse)
    async def calls(request: Request):
        session = require_session(request)
        q = request.query_params
        query = q.get("q", "").strip()[:64]
        mode = q.get("mode", "") if q.get("mode") in model.MODES else ""
        outcome = q.get("outcome", "") if q.get("outcome") in (*model.OUTCOMES, "unfinished") else ""
        day = q.get("day", "") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", q.get("day", "")) else ""
        before = q.get("before", "")
        try:
            min_s = max(0, min(int(q.get("min_s") or 0), 86400))
        except ValueError:
            min_s = 0
        if before and (not CALL_ID_RE.match(before) or ".." in before):
            before = ""
        filters = {"q": query, "mode": mode, "outcome": outcome, "min_s": min_s or "", "day": day}
        filtering = any(filters.values())
        query_digits = number_key(query) if re.fullmatch(r"[\d\s()+-]{3,}", query) else ""
        needle = query.casefold()

        def keep(c: dict) -> bool:
            if mode and c["mode"] != mode:
                return False
            if outcome == "unfinished" and not c["unfinished"]:
                return False
            if outcome and outcome != "unfinished" and c["outcome"] != outcome:
                return False
            if min_s and (c["duration_s"] or 0) < min_s:
                return False
            if day and model.local_date(c["started_at"], tz) != day:
                return False
            if query:
                hay = " ".join(
                    str(c.get(k) or "") for k in ("caller", "caller_name", "contact", "target", "extension")
                ).casefold()
                if needle not in hay and not (query_digits and query_digits in number_key(c["caller"])):
                    return False
            return True

        scanned = 0
        found: list[dict] = []
        cursor = before or None
        more = False
        if not filtering:
            found = await fetch_calls(PAGE_SIZE, cursor)
            scanned = len(found)
            more = len(found) >= PAGE_SIZE
            cursor = found[-1]["id"] if found else None
        else:
            while scanned < SEARCH_SCAN and len(found) < PAGE_SIZE:
                batch = await fetch_calls(ENGINE_BATCH, cursor)
                if not batch:
                    more = False
                    break
                more = len(batch) >= ENGINE_BATCH
                for c in batch:
                    scanned += 1
                    cursor = c["id"]
                    if keep(c):
                        found.append(c)
                        if len(found) >= PAGE_SIZE:
                            more = True
                            break
                if day and batch and model.local_date(batch[-1]["started_at"], tz) < day:
                    more = False  # newest first: nothing older can be on that day
                    break
                if not more:
                    break
        older_url = None
        if more and cursor:
            older_url = "/calls?" + urlencode({**{k: v for k, v in filters.items() if v}, "before": cursor})
        newest_url = "/calls" + (
            "?" + urlencode({k: v for k, v in filters.items() if v}) if filtering else ""
        )
        return render(
            request,
            "calls.html",
            session,
            calls=found,
            scanned=scanned,
            filtering=filtering,
            filters=filters,
            older_url=older_url,
            newest_url=newest_url,
            before=before,
        )

    async def load_call(call_id: str) -> dict:
        call = model.call(await engine.call(valid_id(call_id)))
        if call is None:
            raise EngineError("Not found on the engine.", 404)
        return with_names([call])[0]

    @app.get("/calls/{call_id}", response_class=HTMLResponse)
    async def call_detail(request: Request, call_id: str):
        session = require_session(request)
        call = await load_call(call_id)
        turns = call.get("turns") or []
        messages = []
        with contextlib.suppress(EngineError):
            messages = [m for m in model.messages(await engine.messages("all")) if m["call_id"] == call["id"]]
        lists = {}
        with contextlib.suppress(EngineError):
            for kind in LIST_KINDS:
                lists[kind] = {number_key(n) for n in model.numbers(await engine.get_list(kind))}
        caller_key = number_key(call["caller"])
        timed = [t for t in turns if t["role"] == "attendant" and t["first_words_ms"]]
        llm = [t for t in turns if t["role"] == "attendant" and t["llm_ms"]]
        stt = [t for t in turns if t["role"] == "caller" and t["stt_ms"]]
        summary = {
            "turns": sum(1 for t in turns if t["role"] in ("caller", "attendant")),
            "tools": sum(1 for t in turns if t["role"] == "tool"),
            "avg_first_words": (sum(t["first_words_ms"] for t in timed) / len(timed) if timed else None),
            "avg_llm": (sum(t["llm_ms"] for t in llm) / len(llm) if llm else None),
            "avg_stt": (sum(t["stt_ms"] for t in stt) / len(stt) if stt else None),
        }
        return render(
            request,
            "call_detail.html",
            session,
            call=call,
            turns=turns,
            summary=summary,
            messages=messages,
            on_allow=bool(caller_key) and caller_key in lists.get("allow", set()),
            on_block=bool(caller_key) and caller_key in lists.get("block", set()),
            dialable=len(caller_key) >= 3 and call["mode"] == "outside",
        )

    @app.get("/calls/{call_id}/transcript.txt")
    async def call_text(request: Request, call_id: str):
        require_session(request)
        call = await load_call(call_id)
        f = templates.env.filters
        who = call["contact"] or call["caller_name"]
        number = f["phone"](call["caller"]) if call["caller"] else "number withheld"
        lines = [
            f"Call {call['id']}",
            f"Caller:   {f'{who} ({number})' if who else number}",
            f"Started:  {f['datetime'](call['started_at'], '%A %-d %B %Y, %H:%M:%S')}",
            f"Ended:    {f['datetime'](call['ended_at'], '%A %-d %B %Y, %H:%M:%S')}",
            f"Mode:     {f['mode_label'](call['mode'])}",
            f"Outcome:  {f['outcome_label'](call['outcome']) if call['outcome'] else 'Unfinished'}"
            + (
                f" ({call['target']}{', ext ' + call['extension'] if call['extension'] else ''})"
                if call["target"]
                else ""
            ),
            f"Duration: {f['duration'](call['duration_s'])}",
            "",
        ]
        for t in call.get("turns") or []:
            at = f["offset"](t["t_ms"])
            if t["role"] == "tool":
                args = ", ".join(f"{k}={v}" for k, v in (t["args"] or {}).items())
                result = json.dumps(t["result"], ensure_ascii=False) if t["result"] is not None else ""
                lines.append(f"[{at}] Tool {t['tool'] or 'tool'}({args}){' -> ' + result if result else ''}")
            elif t["role"] == "system":
                lines.append(f"[{at}] ({t['text']})")
            else:
                timing = []
                if t["stt_ms"]:
                    timing.append(f"STT {f['ms'](t['stt_ms'])}")
                if t["llm_ms"]:
                    timing.append(f"LLM {f['ms'](t['llm_ms'])}")
                if t["first_words_ms"]:
                    timing.append(f"first words {f['ms'](t['first_words_ms'])}")
                label = "Attendant" if t["role"] == "attendant" else "Caller"
                lines.append(f"[{at}] {label}: {t['text']}" + (f"  [{', '.join(timing)}]" if timing else ""))
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", call["id"])
        return Response(
            "\n".join(lines) + "\n",
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="call-{safe}.txt"'},
        )

    @app.get("/calls/{call_id}/recording")
    async def recording(request: Request, call_id: str):
        require_session(request)
        byte_range = request.headers.get("range", "").strip()
        if byte_range and not re.fullmatch(r"bytes=\d*-\d*", byte_range):
            byte_range = ""
        upstream = await engine.open_recording(valid_id(call_id), byte_range or None)
        if upstream is None:
            return Response("No recording for this call.", status_code=404, media_type="text/plain")
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
        if request.query_params.get("download"):
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", call_id)
            headers["Content-Disposition"] = f'attachment; filename="call-{safe}.wav"'
        if upstream.status_code in (206, 416) or not byte_range:
            # The engine handled the range (or none was asked for): stream it straight through.
            for key in ("content-length", "content-range"):
                if key in upstream.headers:
                    headers[key.title()] = upstream.headers[key]
            if upstream.status_code == 416:
                await upstream.aclose()
                return Response(status_code=416, headers=headers)
            return StreamingResponse(
                upstream.aiter_bytes(),
                status_code=upstream.status_code,
                media_type="audio/wav",
                headers=headers,
                background=BackgroundTask(upstream.aclose),
            )
        # An engine without range support: slice the whole file here.
        try:
            data = await read_capped(upstream)
        finally:
            await upstream.aclose()
        size = len(data)
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", byte_range)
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

    # --- messages --------------------------------------------------------------------
    @app.get("/messages", response_class=HTMLResponse)
    async def messages(request: Request):
        session = require_session(request)
        status = request.query_params.get("status", "new")
        if status not in MESSAGE_FILTERS:
            status = "new"
        everything = model.messages(await engine.messages("all"))
        items = everything if status == "all" else [m for m in everything if m["status"] == status]
        counts = {
            "new": sum(1 for m in everything if m["status"] == "new"),
            "done": sum(1 for m in everything if m["status"] == "done"),
            "all": len(everything),
        }
        names = book.names()
        for m in items:
            m["contact"] = names.get(number_key(m["callback_number"])) or names.get(
                number_key(m["caller_number"])
            )
        return render(request, "messages.html", session, messages=items, status=status, counts=counts)

    @app.post("/messages/done-all")
    async def messages_done_all(request: Request):
        await require_csrf(request)
        for m in model.messages(await engine.messages("new")):
            if MESSAGE_ID_RE.match(m["id"]):
                await engine.set_message_status(m["id"], "done")
        return redirect("/messages?ok=all-done")

    @app.post("/messages/{message_id}")
    async def message_update(request: Request, message_id: str):
        _session, form = await require_csrf(request)
        new_status = form.get("status")
        if new_status not in ("new", "done"):
            return Response("Invalid status.", status_code=400, media_type="text/plain")
        if not MESSAGE_ID_RE.match(message_id):
            raise EngineError("Not found on the engine.", 404)
        await engine.set_message_status(message_id, new_status)
        if request.headers.get("x-requested-with"):
            return {"ok": True, "status": new_status, "new_messages": await new_message_count()}
        return redirect(with_notice(safe_path(form.get("back"), "/messages"), "marked"))

    # --- contacts and lists ------------------------------------------------------------
    async def lists_page(request: Request, session: Session, status_code=200, errors=None, typed=None):
        data = {kind: model.numbers(await engine.get_list(kind)) for kind in LIST_KINDS}
        names = book.names()
        keyed = {kind: {number_key(n) for n in data[kind]} for kind in LIST_KINDS}
        people = [
            {
                **c,
                "allow": number_key(c["number"]) in keyed["allow"],
                "block": number_key(c["number"]) in keyed["block"],
            }
            for c in book.all()
        ]
        rows = {
            kind: [{"number": n, "name": names.get(number_key(n))} for n in data[kind]] for kind in LIST_KINDS
        }
        return render(
            request,
            "lists.html",
            session,
            status_code=status_code,
            lists=data,
            rows=rows,
            people=people,
            errors=errors or {},
            typed=typed or {},
            contacts_error=book.error,
        )

    @app.get("/lists", response_class=HTMLResponse)
    async def lists(request: Request):
        session = require_session(request)
        return await lists_page(request, session)

    @app.get("/contacts")
    async def contacts_page(request: Request):
        require_session(request)
        return redirect("/lists#contacts")

    @app.post("/contacts")
    async def contacts_update(request: Request):
        session, form = await require_csrf(request)
        action = form.get("action")
        number = str(form.get("number", ""))[:64]
        if action == "save":
            error = book.set(number, str(form.get("name", ""))[:200])
        elif action == "remove":
            error = book.remove(number)
        else:
            error = "Unknown action."
        if error:
            typed = {"number": number, "name": str(form.get("name", ""))[:60]}
            return await lists_page(request, session, 400, errors={"contacts": error}, typed=typed)
        return redirect(with_notice(safe_path(form.get("back"), "/lists#contacts"), "contact-saved"))

    @app.post("/lists/{kind}")
    async def list_update(request: Request, kind: str):
        session, form = await require_csrf(request)
        if kind not in LIST_KINDS:
            return Response("Unknown list.", status_code=404, media_type="text/plain")
        action = form.get("action")
        current = model.numbers(await engine.get_list(kind))
        error = None
        if action == "add":
            number = normalise_number(str(form.get("number", "")))
            if number is None:
                error = "Enter a phone number of 3 to 15 digits."
            elif number_key(number) not in {number_key(n) for n in current}:
                current = [*current, number]
                name = str(form.get("name", "")).strip()
                if name and book.writable:
                    error = book.set(number, name)
        elif action == "remove":
            target = number_key(str(form.get("number", "")))
            current = [n for n in current if number_key(n) != target]
        elif action == "replace":
            lines = [ln for ln in str(form.get("numbers", "")).splitlines() if ln.strip()]
            parsed = [normalise_number(ln) for ln in lines]
            bad = [ln.strip()[:40] for ln, p in zip(lines, parsed, strict=True) if p is None]
            if bad:
                error = "Not valid phone numbers: " + ", ".join(bad[:5])
            elif len(parsed) > 1000:
                error = "Lists are limited to 1,000 numbers."
            else:
                current = list(dict.fromkeys(p for p in parsed if p))
        else:
            error = "Unknown action."
        if error:
            return await lists_page(request, session, 400, errors={kind: error})
        await engine.put_list(kind, current)
        back = safe_path(form.get("back"), "")
        if back:
            return redirect(with_notice(back, "list-saved"))
        return redirect(f"/lists?ok=list-saved#{kind}")

    # --- settings --------------------------------------------------------------------
    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        session = require_session(request)
        current = model.settings(await engine.settings())
        return render(request, "settings.html", session, s=current, errors={}, voices=voices_for(current))

    def voices_for(current: dict) -> list[str]:
        voice = str(current.get("voice") or "")
        return list(dict.fromkeys([voice, *VOICE_SUGGESTIONS] if voice else VOICE_SUGGESTIONS))

    @app.post("/settings")
    async def settings_save(request: Request):
        session, form = await require_csrf(request)
        current = model.settings(await engine.settings())
        changes, errors = parse_settings_form(form, current)

        def show(errs: dict, status_code=400):
            merged = {**current, **changes, **{k: form.get(k, "") for k in errs if k != "_engine"}}
            return render(
                request,
                "settings.html",
                session,
                status_code=status_code,
                s=merged,
                errors=errs,
                voices=voices_for(current),
            )

        if errors:
            return show(errors)
        diff = {k: v for k, v in changes.items() if current.get(k) != v}
        if diff:
            try:
                await engine.update_settings(diff)
            except EngineError as exc:
                if exc.status != 400:
                    raise
                if "voice" in exc.message.lower() and "voice" in diff:
                    return show({"voice": exc.message})  # the engine lists the voices it has
                return show({"_engine": f"The engine refused the change: {exc.message}"})
            log.info("settings changed: %s", ", ".join(sorted(diff)))
        return redirect("/settings?ok=saved")

    # --- voice ID ----------------------------------------------------------------------
    async def voice_state() -> dict | None:
        """The engine's voice ID summary, or None when this engine has voice ID off or doesn't know it."""
        try:
            data = await engine.voice()
        except EngineError as exc:
            if exc.status == 404:
                return None
            raise
        return model.voice(data)

    def known_person(state: dict | None, name: str) -> str:
        if state is None or not PERSON_RE.match(name or ""):
            raise EngineError("Not found on the engine.", 404)
        for p in state["people"]:
            if p["person"] == name:
                return name
        raise EngineError("Not found on the engine.", 404)

    @app.get("/voice", response_class=HTMLResponse)
    async def voice_page(request: Request):
        session = require_session(request)
        state = await voice_state()
        return render(request, "voice.html", session, v=state, errors={})

    @app.get("/voice/state")
    async def voice_json(request: Request):
        require_session(request)
        state = await voice_state()
        return {"enabled": state is not None, "enrolment": state["enrolment"] if state else None}

    @app.post("/voice/enrol")
    async def voice_enrol(request: Request):
        session, form = await require_csrf(request)
        state = await voice_state()
        person = known_person(state, str(form.get("person", "")))
        try:
            await engine.voice_enrol(person)
        except EngineError as exc:
            if exc.status != 400:
                raise
            return render(
                request,
                "voice.html",
                session,
                status_code=400,
                v=state,
                errors={"_": f"Couldn't start: {exc.message}"},
            )
        return redirect(with_notice("/voice", "enrol-armed"))

    @app.post("/voice/cancel")
    async def voice_cancel(request: Request):
        await require_csrf(request)
        await engine.voice_cancel()
        return redirect(with_notice("/voice", "enrol-cancelled"))

    @app.post("/voice/pin")
    async def voice_pin(request: Request):
        session, form = await require_csrf(request)
        state = await voice_state()
        person = known_person(state, str(form.get("person", "")))
        if form.get("action") == "remove":
            await engine.voice_pin(person, None)
            return redirect(with_notice("/voice", "pin-removed"))
        pin, again = str(form.get("pin", "")), str(form.get("pin_again", ""))
        error = ""
        if not PIN_RE.match(pin):
            error = "A PIN is 4 to 6 digits."
        elif pin != again:
            error = "The two PINs don't match."
        elif len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210":
            error = "Pick a PIN that isn't all one digit or a run like 1234."
        if error:
            return render(request, "voice.html", session, status_code=400, v=state, errors={person: error})
        await engine.voice_pin(person, pin)
        log.info("voice ID: PIN set for %s", person)
        return redirect(with_notice("/voice", "pin-saved"))

    @app.post("/voice/forget")
    async def voice_forget(request: Request):
        _session, form = await require_csrf(request)
        state = await voice_state()
        person = known_person(state, str(form.get("person", "")))
        await engine.voice_forget(person)
        log.info("voice ID: deleted for %s", person)
        return redirect(with_notice("/voice", "voice-forgotten"))

    # --- stats -----------------------------------------------------------------------
    @app.get("/stats", response_class=HTMLResponse)
    async def stats(request: Request):
        session = require_session(request)
        try:
            days = int(request.query_params.get("days", 30))
        except ValueError:
            days = 30
        if days not in STATS_RANGES:
            days = 30
        data = model.stats(await engine.stats(days))
        per_day = data["per_day"]
        totals = {k: sum(d[k] for d in per_day) for k in ("calls", "messages", "transfers")}

        # Breakdowns from the call list itself (the engine's stats only count per day).
        first_day = (datetime.now(tz).date() - timedelta(days=days - 1)).isoformat()
        outcomes: Counter = Counter()
        hours = [0] * 24
        callers: Counter = Counter()
        caller_names: dict[str, str] = {}
        durations: list[float] = []
        scanned = 0
        complete = True
        cursor = None
        with contextlib.suppress(EngineError):
            while scanned < STATS_SCAN:
                batch = await fetch_calls(ENGINE_BATCH, cursor)
                if not batch:
                    break
                stop = False
                for c in batch:
                    cursor = c["id"]
                    if model.local_date(c["started_at"], tz) < first_day:
                        stop = True
                        break
                    scanned += 1
                    outcomes[c["outcome"] or ("in_progress" if c["in_progress"] else "unfinished")] += 1
                    hour = model.local_hour(c["started_at"], tz)
                    if hour is not None:
                        hours[hour] += 1
                    if c["duration_s"] is not None:
                        durations.append(c["duration_s"])
                    if c["mode"] == "outside" and c["caller"]:
                        key = number_key(c["caller"])
                        callers[key] += 1
                        caller_names[key] = c["contact"] or caller_names.get(key) or c["caller_name"]
                if stop or len(batch) < ENGINE_BATCH:
                    break
            else:
                complete = False
        top_callers = [
            {"number": k, "name": caller_names.get(k, ""), "calls": n} for k, n in callers.most_common(5)
        ]
        breakdown = [
            {"key": k, "label": OUTCOME_LABELS.get(k, k.replace("_", " ").capitalize()), "n": n}
            for k, n in outcomes.most_common()
        ]
        hour_rows = [{"date": f"{h:02d}:00", "calls": n} for h, n in enumerate(hours)]
        busiest = max(range(24), key=lambda h: hours[h]) if any(hours) else None
        return render(
            request,
            "stats.html",
            session,
            data=data,
            per_day=per_day,
            totals=totals,
            days=days,
            ranges=STATS_RANGES,
            breakdown=breakdown,
            breakdown_total=sum(outcomes.values()),
            top_callers=top_callers,
            avg_duration=(sum(durations) / len(durations) if durations else None),
            busiest=busiest,
            scanned=scanned,
            complete=complete,
            calls_chart=bar_chart(per_day, "calls", "Calls"),
            hours_chart=bar_chart(hour_rows, "calls", "Calls", unit="hour", every=3),
            outcomes_chart=line_chart(per_day, [("messages", "Messages"), ("transfers", "Transfers")]),
        )

    # --- health ----------------------------------------------------------------------
    @app.get("/health", response_class=HTMLResponse)
    async def health(request: Request):
        session = require_session(request)
        status = None
        error = None
        week = None
        started = time.monotonic()
        try:
            status = model.status(await engine.status())
            if status is None:
                error = "The engine returned a response the dashboard did not expect."
        except EngineError as exc:
            error = exc.message
        latency_ms = (time.monotonic() - started) * 1000
        updates = None
        updates_note = None
        if status is not None:
            with contextlib.suppress(EngineError):
                week = model.stats(await engine.stats(7))
            try:
                updates = model.updates(await engine.updates())
            except UpdatesUnsupported as exc:
                updates_note = exc.message
            except EngineError as exc:
                updates_note = exc.message
        return render(
            request,
            "health.html",
            session,
            status=status,
            error=error,
            week=week,
            updates=updates,
            updates_note=updates_note,
            update_error=request.query_params.get("update_error", "")[:200],
            api_ms=latency_ms,
            engine_url=settings.engine_url,
            data_dir=settings.data_dir,
            contacts_count=len(book.all()),
            contacts_error=book.error,
        )

    @app.post("/updates/check")
    async def updates_check(request: Request):
        """The only route that makes anything look outside the LAN, and only when pressed."""
        await require_csrf(request)
        try:
            await engine.check_updates(__version__)
        except UpdatesUnsupported as exc:
            return redirect("/health?" + urlencode({"update_error": exc.message}) + "#updates")
        except EngineError as exc:
            return redirect(
                "/health?" + urlencode({"update_error": f"The check failed: {exc.message}"}) + "#updates"
            )
        log.info("update check requested")
        return redirect("/health?ok=checked#updates")

    @app.get("/api/status")
    async def status_json(request: Request):
        """Small JSON endpoint for the header pill and the message badge."""
        require_session(request)
        status = await try_status()
        if status is None:
            return JSONResponse({"ok": False}, status_code=502)
        return {"ok": True, **status, "new_messages": await new_message_count()}

    @app.post("/theme")
    async def set_theme(request: Request):
        _session, form = await require_csrf(request)
        value = form.get("theme", "auto")
        if value not in {"light", "dark", "auto"}:
            value = "auto"
        back = urlparse(request.headers.get("referer") or "/live")
        resp = redirect(safe_next(back.path + (f"?{back.query}" if back.query else "")))
        resp.set_cookie(
            "nad_theme",
            str(value),
            max_age=365 * 86400,
            samesite="lax",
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
                        text = message if isinstance(message, str) else message.decode("utf-8", "replace")
                        await ws.send_text(text)

                async def pump_down():
                    while True:
                        await ws.receive_text()  # ignore input; raises on disconnect

                async def check_session():
                    # Signing out (or the session expiring) closes the live feed too.
                    while sessions.load(ws.cookies.get(SESSION_COOKIE)) is not None:
                        await asyncio.sleep(30)

                tasks = [
                    asyncio.create_task(pump_up()),
                    asyncio.create_task(pump_down()),
                    asyncio.create_task(check_session()),
                ]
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


def parse_settings_form(form: dict[str, Any], current: dict[str, Any] | None = None) -> tuple[dict, dict]:
    """Validate the settings form. Returns (changes, errors).

    Only settings the engine reported are sent back, so an older engine without (say) the
    after-hours settings never sees keys it would refuse.
    """
    known = set(current) if current else None

    def wanted(key: str) -> bool:
        return known is None or key in known

    changes: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for key in ("answering_outside", "record_calls", "after_hours_enabled"):
        if wanted(key) and (key != "after_hours_enabled" or known is not None):
            changes[key] = _as_bool(form, key)
    if wanted("voice"):
        voice = str(form.get("voice", "")).strip()
        if not VOICE_RE.fullmatch(voice):
            errors["voice"] = (
                "Enter a voice name such as af_heart: two letters, an underscore, then the name."
            )
        else:
            changes["voice"] = voice

    def number(key: str, kind, lo, hi, label: str):
        if not wanted(key):
            return
        raw = str(form.get(key, "")).strip()
        try:
            value = kind(raw)
        except ValueError:
            errors[key] = f"{label} must be a number."
            return
        if not (lo <= value <= hi):  # also false for NaN
            errors[key] = f"{label} must be between {lo:g} and {hi:g}."
            return
        changes[key] = value

    number("barge_rms", int, 0, 32767, "Barge-in level")
    number("barge_echo_factor", float, 0.0, 10.0, "Echo factor")
    number("max_call_seconds", int, 30, 3600, "Maximum call length")
    # Newer engines: only when the engine reports them.
    if known is not None and "background_ratio" in known:
        number("background_ratio", float, 0.0, 1.0, "Background guard")
    if known is not None and "ask_name_prompt" in known:
        if isinstance(current.get("ask_name_prompt"), bool):
            changes["ask_name_prompt"] = _as_bool(form, "ask_name_prompt")
        elif isinstance(current.get("ask_name_prompt"), str):
            prompt = " ".join(str(form.get("ask_name_prompt", "")).split())
            if len(prompt) > 300:
                errors["ask_name_prompt"] = "Keep the question under 300 characters."
            else:
                changes["ask_name_prompt"] = prompt
    for key, label in (("after_hours_start", "Start"), ("after_hours_end", "End")):
        if known is not None and key in known:
            raw = str(form.get(key, "")).strip()[:5]
            if not TIME_RE.fullmatch(raw):
                errors[key] = f"{label} must be a time such as 22:00."
            else:
                changes[key] = raw
    if (
        "after_hours_start" in changes
        and changes.get("after_hours_start") == changes.get("after_hours_end")
        and changes.get("after_hours_enabled")
    ):
        errors["after_hours_end"] = "The end time must differ from the start time."
    return changes, errors

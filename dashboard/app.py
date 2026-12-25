"""FastAPI application: pages, auth, CSRF and the engine proxy."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlparse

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


def asset_version() -> str:
    """A short hash of every static file: versioned URLs change whenever any of them does."""
    digest = hashlib.sha256()
    for f in sorted((HERE / "static").rglob("*")):
        if f.is_file():
            digest.update(f.read_bytes())
    return digest.hexdigest()[:10]


# Main navigation: (path, label, icon). The first four are tabs on a phone; the rest sit under More.
SECTIONS = (
    ("/live", "Live", "pulse"),
    ("/calls", "Calls", "list"),
    ("/messages", "Messages", "inbox"),
    ("/lists", "Contacts", "shield"),
    ("/voice", "Voice ID", "mic"),
    ("/security", "Security log", "alert"),
    ("/learning", "Learning", "spark"),
    ("/test-call", "Test call", "phone"),
    ("/settings", "Settings", "sliders"),
    ("/stats", "Stats", "chart"),
    ("/health", "Health", "heart"),
)
TAB_COUNT = 4

LIST_KINDS = ("allow", "block")
MESSAGE_FILTERS = ("new", "done", "all")
STATS_RANGES = (7, 30, 90)
PAGE_SIZE = 50
ENGINE_BATCH = 500  # the engine's largest page
CONTACTS_RETRY = 30  # seconds before the engine is sent the contacts again
CONTACTS_RETRY_LONG = 3600  # ... when it can't take them until it is updated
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
    "all-done": "Messages marked done.",
    "none-marked": "Nothing was marked: that page was out of date. It is reloaded now, so please try again.",
    "answering-on": "The attendant is answering the outside line.",
    "answering-off": "The attendant has stopped answering the outside line.",
    "logged-out": "You have been signed out.",
    "checked": "Checked for updates.",
    "expired": "Please sign in to continue.",
    "enrol-armed": "Voice ID set-up is waiting for the call.",
    "enrol-cancelled": "Voice ID set-up cancelled.",
    "pin-saved": "PIN saved.",
    "note-saved": "Note saved. The attendant won't change it.",
    "note-forgotten": "Forgotten: the note and how that number sounds.",
    "rule-added": "Rule added. The attendant uses it from the next call.",
    "rule-approved": "Rule approved. The attendant uses it from the next call.",
    "rule-rejected": "Suggestion turned down.",
    "rule-removed": "Rule removed.",
    "rule-saved": "Rule saved.",
    "review-none": "Review done: nothing new to suggest.",
    "review-some": "Review done: new suggestions below.",
    "learning-saved": "Learning settings saved.",
    "pin-removed": "PIN removed.",
    "voice-forgotten": "Voice ID deleted.",
    "unlocked": "Unlocked: they can try their voice and PIN again now.",
    "approval-saved": "Approval phone saved.",
    "approval-approved": "Test approval: Approved on the phone. Nothing was unlocked.",
    "approval-denied": "Test approval: Denied on the phone. Nothing was changed.",
    "approval-timeout": "Test approval: no answer from the phone in time.",
    "approval-error": "Test approval: Home Assistant couldn't send it. Check its token and the phone's app.",
    "restarting": "The engine is restarting. It's back in about 30 seconds.",
    "install-started": "The update is being installed. This page follows it.",
    "token-saved": "Token saved. The home is on.",
    "token-removed": "Token removed. That home is off.",
    "home-saved": "Home saved.",
    "home-removed": "Home removed.",
}
# Notices that report something that didn't work: shown in the warning colour, not as a success.
WARN_NOTICES = {"approval-timeout", "approval-error", "none-marked"}
EXT_RE = re.compile(r"\d{2,6}")
KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]{0,39}")
DIAL_RE = re.compile(r"[0-9#* ]{1,20}")
URL_RE = re.compile(r"https?://[^\s/]+(/\S*)?")
STAGES = ("answered", "transfer", "message", "emergency", "ended")
WHISPER_MODELS = ("large-v3-turbo", "large-v3", "distil-large-v3", "medium.en", "small.en")
PIN_RE = re.compile(r"^\d{4,6}$")
NOTIFY_RE = re.compile(r"mobile_app_[a-z0-9_]{1,80}")
UPDATE_ENGINE = "Update the engine to 0.12.1 or later to use this."
NOTE_NUMBER_RE = re.compile(r"\+?\d{6,15}")
PERSON_RE = re.compile(r"^[^\x00-\x1f/\\]{1,60}$")
# The engine's own rule for call ids (Asterisk UNIQUEIDs such as 1764999999.12).
CALL_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$")
MESSAGE_ID_RE = re.compile(r"^\d{1,18}$")
_UNSAFE_URL_CHARS = re.compile(r"[\x00-\x20\\\x7f]")


ENGINE_NEEDED = (0, 12, 1)  # the engine this dashboard is made for; older ones lose the newest pages


def engine_at_least(status: dict | None, want: tuple[int, ...]) -> bool | None:
    """Whether the engine's version is at least want; None when it can't be told (e.g. unreachable)."""
    m = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", str((status or {}).get("version") or ""))
    return None if not m else tuple(int(x or 0) for x in m.groups()) >= want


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
    state_dir = Path(settings.data_dir) if settings.data_dir else None  # where the sign-out list is saved
    sessions = SessionManager(
        settings.secret_key,
        settings.session_hours * 3600,
        settings.password_hash,
        revoked_file=state_dir / "revoked-sessions.json" if state_dir else None,
    )
    limiter = LoginRateLimiter(
        settings.login_attempts, settings.login_window_s, settings.login_global_attempts
    )
    book = contacts if contacts is not None else Contacts(settings.data_dir or None)
    tz = settings.tz

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.secret_key_generated:
            log.warning(
                "server.secret_key is not set and there is no writable data folder: using a random key, "
                "so everyone is signed out when the dashboard restarts"
            )
        if not book.writable:
            log.info("contacts are read-only: set server.data_dir to a writable folder to edit them")
        syncing = asyncio.create_task(sync_contacts())
        yield
        syncing.cancel()
        await engine.aclose()

    contacts_changed = asyncio.Event()
    contacts_changed.set()  # once at the start: the engine may have missed a change

    async def sync_contacts() -> None:
        """Send the engine the household's names, now and after each change, until it has them."""
        while True:
            await contacts_changed.wait()
            contacts_changed.clear()
            wait = CONTACTS_RETRY
            try:
                people = book.all()
                if book.error or book.path is None or not book.path.is_file():
                    continue  # never replace the engine's names with a lost file's empty list
                await engine.put_contacts(people)
            except EngineError as exc:
                if exc.status in (404, 405, 413):  # an engine before 0.18.0, or more than it takes
                    wait = CONTACTS_RETRY_LONG
                log.info("the engine doesn't have the contacts yet: %s", exc.message)
            except Exception:  # the names must not stop for good because of one bad moment
                log.exception("sending the contacts failed")
            else:
                continue
            with contextlib.suppress(TimeoutError):  # a change is sent at once
                await asyncio.wait_for(contacts_changed.wait(), wait)
            contacts_changed.set()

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
    # The native app signs in for a bearer token: signed like a session, but with its own salt and
    # lifetime, so a token can't be used as a cookie (or the reverse).
    app_tokens = SessionManager(
        settings.secret_key,
        settings.app_token_days * 86400,
        settings.password_hash,
        salt="nad-app-token",
        revoked_file=state_dir / "revoked-app-tokens.json" if state_dir else None,
    )
    app.state.app_tokens = app_tokens

    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.filters.update(make_filters(tz))
    templates.env.globals.update(
        version=__version__,
        asset_v=asset_version(),
        outcome_labels=OUTCOME_LABELS,
        sections=SECTIONS,
        tab_count=TAB_COUNT,
    )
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

    def render(request: Request, name: str, session: Session | None, status_code=200, **ctx):
        ok = request.query_params.get("ok", "")
        notice = NOTICES.get(ok)
        context = {
            "request": request,
            "session": session,
            "csrf_token": session.csrf if session else "",
            "notice": notice,
            "notice_warn": ok in WARN_NOTICES,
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

    async def fetch_calls(limit: int, before: str | None = None, said: str = "") -> list[dict]:
        return with_names(model.calls(await engine.calls(limit=limit, before=before or None, said=said)))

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
            code = 404 if exc.status == 404 and request.url.path.startswith("/api/app/") else 502
            return JSONResponse({"ok": False, "error": exc.message}, status_code=code)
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
        elif request.query_params.get("v") == templates.env.globals["asset_v"]:
            # The URL changes whenever any static file does, so the browser never needs to ask again.
            response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        else:
            response.headers.setdefault("Cache-Control", "public, max-age=86400")
        return response

    @app.middleware("http")
    async def renew_session(request: Request, call_next):
        # Sliding sessions: using the dashboard keeps you signed in. Restarts of the engine or the dashboard
        # never sign anyone out (the cookie is checked against server.secret_key only).
        response = await call_next(request)
        session = current_session(request)
        if (
            session is not None
            and sessions.needs_renewal(session)
            and not any(c.startswith(SESSION_COOKIE + "=") for c in response.headers.getlist("set-cookie"))
        ):
            set_session_cookie(response, sessions.renew(session))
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
        limiter.record_failure(client)  # taken back below if the password is right
        ok = await asyncio.to_thread(check_login, settings, username, password)
        if not ok:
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
        status_task = asyncio.create_task(try_status())  # in parallel with the call list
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
        status = await status_task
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

    @app.get("/more", response_class=HTMLResponse)
    async def more(request: Request):
        """The phone tab bar's last tab: the sections that don't fit in the bar, and signing out."""
        return render(request, "more.html", require_session(request))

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
                if (
                    not c["said"]
                    and needle not in hay
                    and not (query_digits and query_digits in number_key(c["caller"]))
                ):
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
            said = query if len(query) >= 3 else ""
            while scanned < SEARCH_SCAN and len(found) < PAGE_SIZE:
                batch = await fetch_calls(ENGINE_BATCH, cursor, said)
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
        return await serve_recording(request, call_id)

    async def serve_recording(request: Request, call_id: str) -> Response:
        """Stream a call's recording from the engine (range requests pass through)."""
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
        items, counts = await message_list(status)
        return render(request, "messages.html", session, messages=items, status=status, counts=counts)

    async def message_list(status: str) -> tuple[list[dict], dict[str, int]]:
        """Messages with one status (or all), the count for each filter, and contact names."""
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
        return items, counts

    @app.post("/messages/done-all")
    async def messages_done_all(request: Request):
        _session, form = await require_csrf(request)
        if not form.get("ids"):  # a page loaded before the dashboard was updated
            return redirect("/messages?ok=none-marked")
        shown = str(form["ids"]).split(",")  # one that arrived since the page loaded stays new
        for m in model.messages(await engine.messages("new")):
            if m["id"] in shown and MESSAGE_ID_RE.match(m["id"]):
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
    async def lists_state() -> dict[str, Any]:
        """Contacts with their list membership, and each list's numbers with names."""
        got = await asyncio.gather(*(engine.get_list(kind) for kind in LIST_KINDS))
        data = {kind: model.numbers(raw) for kind, raw in zip(LIST_KINDS, got, strict=True)}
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
        return {"lists": data, "rows": rows, "people": people}

    async def lists_page(request: Request, session: Session, status_code=200, errors=None, typed=None):
        return render(
            request,
            "lists.html",
            session,
            status_code=status_code,
            **await lists_state(),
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
        error = change_contact(form)
        number = str(form.get("number", ""))[:64]
        if error:
            typed = {"number": number, "name": str(form.get("name", ""))[:60]}
            return await lists_page(request, session, 400, errors={"contacts": error}, typed=typed)
        return redirect(with_notice(safe_path(form.get("back"), "/lists#contacts"), "contact-saved"))

    def change_contact(form: dict) -> str | None:
        action = form.get("action")
        number = str(form.get("number", ""))[:64]
        if action in ("save", "remove"):
            contacts_changed.set()
        if action == "save":
            return book.set(number, str(form.get("name", ""))[:200])
        if action == "remove":
            return book.remove(number)
        return "Unknown action."

    @app.post("/lists/{kind}")
    async def list_update(request: Request, kind: str):
        session, form = await require_csrf(request)
        if kind not in LIST_KINDS:
            return Response("Unknown list.", status_code=404, media_type="text/plain")
        error = await change_list(kind, form)
        if error:
            return await lists_page(request, session, 400, errors={kind: error})
        back = safe_path(form.get("back"), "")
        if back:
            return redirect(with_notice(back, "list-saved"))
        return redirect(f"/lists?ok=list-saved#{kind}")

    async def change_list(kind: str, form: dict) -> str | None:
        """Add, remove or replace numbers on the allow or block list. Returns an error, or None."""
        action = form.get("action")
        current = model.numbers(await engine.get_list(kind))
        error = name_error = None
        if action == "add":
            number = normalise_number(str(form.get("number", "")))
            if number is None:
                error = "Enter a phone number of 3 to 15 digits."
            elif number_key(number) not in {number_key(n) for n in current}:
                current = [*current, number]
                name = str(form.get("name", "")).strip()
                if name and book.writable:
                    name_error = book.set(number, name)  # the number is still added
                    contacts_changed.set()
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
            return error
        await engine.put_list(kind, current)
        return name_error

    # --- settings --------------------------------------------------------------------
    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        session = require_session(request)
        current = model.settings(await engine.settings())
        return render(
            request,
            "settings.html",
            session,
            s=current,
            errors={},
            voices=voices_for(current),
            people=people_in(current),
        )

    def people_in(current: dict) -> list[str]:
        """The directory's people, once each: not its rooms ("the kitchen")."""
        directory = current.get("directory") if isinstance(current.get("directory"), dict) else {}
        names = [n for n in directory.values() if isinstance(n, str) and not n.lower().startswith("the ")]
        return list(dict.fromkeys(names))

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
                people=people_in(current),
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

    # --- more settings: people, other homes, AI and speech --------------------------------
    async def save_settings(diff: dict) -> str | None:
        """Sends changed settings; returns the engine's refusal (a sentence) or None."""
        if not diff:
            return None
        try:
            await engine.update_settings(diff)
        except EngineError as exc:
            if exc.status != 400:
                raise
            return f"The engine refused the change: {exc.message}"
        log.info("settings changed: %s", ", ".join(sorted(diff)))
        return None

    def rows(form, prefix_a: str, prefix_b: str) -> list[tuple[str, str, bool]]:
        out = []
        for i in range(200):
            if f"{prefix_a}_{i}" not in form and f"{prefix_b}_{i}" not in form:
                if i > 3:
                    break
                continue
            a_val = str(form.get(f"{prefix_a}_{i}", "")).strip()
            b_val = " ".join(str(form.get(f"{prefix_b}_{i}", "")).split())
            out.append((a_val, b_val, _as_bool(form, f"remove_{prefix_a}_{i}")))
        return out

    def text_field(form, key: str, most: int, label: str, errors: dict, empty_ok=False) -> str:
        value = " ".join(str(form.get(key, "")).split())
        if not value and not empty_ok:
            errors[key] = f"{label} can't be empty."
        elif len(value) > most:
            errors[key] = f"Keep {label.lower()} under {most} characters."
        return value

    @app.get("/settings/people", response_class=HTMLResponse)
    async def people_page(request: Request):
        session = require_session(request)
        current = model.settings(await engine.settings())
        if "directory" not in current:
            return redirect("/settings")
        return render(request, "settings_people.html", session, s=current, errors={})

    @app.post("/settings/people")
    async def people_save(request: Request):
        session, form = await require_csrf(request)
        current = model.settings(await engine.settings())
        errors: dict[str, str] = {}
        changes: dict[str, Any] = {
            "household": text_field(form, "household", 80, "The household name", errors),
            "home_name": text_field(form, "home_name", 40, "This home's short name", errors, empty_ok=True),
            "internal_requires_directory": _as_bool(form, "internal_requires_directory"),
            "greeting": text_field(form, "greeting", 300, "The greeting", errors),
            "after_hours_greeting": text_field(
                form, "after_hours_greeting", 300, "The quiet-hours greeting", errors
            ),
            "recording_notice": text_field(form, "recording_notice", 120, "The recording notice", errors),
        }
        directory: dict[str, str] = {}
        for ext, name, remove in rows(form, "ext", "name"):
            if remove or (not ext and not name):
                continue
            if not EXT_RE.fullmatch(ext):
                errors["directory"] = f"Extension {ext or '(blank)'} must be 2 to 6 digits."
            elif not name or len(name) > 40:
                errors["directory"] = f"Give extension {ext} a name of up to 40 characters."
            elif ext in directory:
                errors["directory"] = f"Extension {ext} is listed twice."
            else:
                directory[ext] = name
        changes["directory"] = dict(sorted(directory.items()))
        operator = str(form.get("operator_ext", "")).strip()
        if operator and operator not in directory:
            errors["operator_ext"] = "Pick an extension from the list above, or none."
        changes["operator_ext"] = operator
        prons: dict[str, str] = {}
        for word, sounds, remove in rows(form, "word", "sounds"):
            if remove or (not word and not sounds):
                continue
            if not WORD_RE.fullmatch(word) or not sounds or len(sounds) > 60:
                errors["pronunciations"] = f"“{word or '(blank)'}” needs a single word and its sounds."
            else:
                prons[word] = sounds
        changes["pronunciations"] = prons
        changes = {k: v for k, v in changes.items() if k in current}
        if not errors:
            refused = await save_settings({k: v for k, v in changes.items() if current.get(k) != v})
            if refused is None:
                return redirect("/settings/people?ok=saved")
            errors["_engine"] = refused
        return render(
            request, "settings_people.html", session, status_code=400, s={**current, **changes}, errors=errors
        )

    @app.get("/settings/ai", response_class=HTMLResponse)
    async def ai_page(request: Request):
        session = require_session(request)
        current = model.settings(await engine.settings())
        if "llm_url" not in current:
            return redirect("/settings")
        status = await try_status()
        return render(
            request,
            "settings_ai.html",
            session,
            s=current,
            errors={},
            whisper_models=WHISPER_MODELS,
            restart_needed=(status or {}).get("restart_needed", []),
        )

    @app.post("/settings/ai")
    async def ai_save(request: Request):
        session, form = await require_csrf(request)
        current = model.settings(await engine.settings())
        errors: dict[str, str] = {}
        changes: dict[str, Any] = {}
        url = str(form.get("llm_url", "")).strip()
        if not URL_RE.fullmatch(url):
            errors["llm_url"] = "Enter an address such as http://127.0.0.1:8081/v1."
        changes["llm_url"] = url
        changes["llm_model"] = text_field(form, "llm_model", 80, "The model name", errors)
        whisper = str(form.get("whisper_model", ""))
        if whisper not in WHISPER_MODELS:
            errors["whisper_model"] = "Pick a speech-to-text model from the list."
        changes["whisper_model"] = whisper
        for key, kind, lo, hi, label in (
            ("llm_slot", int, -1, 15, "The slot"),
            ("tts_speed", float, 0.7, 1.3, "Speaking speed"),
            ("retention_days", int, 7, 3650, "Days to keep the call log"),
        ):
            try:
                value = kind(str(form.get(key, "")).strip())
                if not lo <= value <= hi:
                    raise ValueError
                changes[key] = value
            except ValueError:
                errors[key] = f"{label} must be between {lo:g} and {hi:g}."
                changes[key] = form.get(key, "")
        changes = {k: v for k, v in changes.items() if k in current}
        if not errors:
            refused = await save_settings({k: v for k, v in changes.items() if current.get(k) != v})
            if refused is None:
                return redirect("/settings/ai?ok=saved")
            errors["_engine"] = refused
        return render(
            request,
            "settings_ai.html",
            session,
            status_code=400,
            s={**current, **changes},
            errors=errors,
            whisper_models=WHISPER_MODELS,
            restart_needed=[],
        )

    async def homes_state() -> tuple[dict, list]:
        current = model.settings(await engine.settings())
        try:
            homes = model.homes(await engine.homes())
        except EngineError:
            homes = model.homes(current.get("other_homes") or [])
        return current, homes

    @app.get("/settings/homes", response_class=HTMLResponse)
    async def homes_page(request: Request):
        session = require_session(request)
        current, homes = await homes_state()
        if "other_homes" not in current:
            return redirect("/settings")
        return render(
            request, "settings_homes.html", session, s=current, homes=homes, errors={}, stages=STAGES
        )

    @app.post("/settings/homes")
    async def homes_save(request: Request):
        session, form = await require_csrf(request)
        current, homes = await homes_state()
        listed = [
            {k: v for k, v in h.items() if k != "token_set" and (v or k in ("key", "name", "ha_url"))}
            for h in homes
        ]
        action = str(form.get("action", ""))
        key = str(form.get("key", "")).strip().lower()
        errors: dict[str, str] = {}
        if action == "remove":
            new = [h for h in listed if h["key"] != key]
            with contextlib.suppress(EngineError):
                await engine.set_home_token(key, None)  # don't leave its token behind
            refused = await save_settings({"other_homes": new})
            if refused is None:
                return redirect("/settings/homes?ok=home-removed")
            errors["_engine"] = refused
        else:
            existing = next((h for h in listed if h["key"] == key), None)
            home = {
                "key": key,
                "name": " ".join(str(form.get("name", "")).split())[:60],
                "ha_url": str(form.get("ha_url", "")).strip(),
                "agent_id": str(form.get("agent_id", "")).strip() or "conversation.home_assistant",
                "announce_script": str(form.get("announce_script", "")).strip(),
                "announce_stages": [st for st in STAGES if _as_bool(form, f"stage_{st}")],
            }
            if not KEY_RE.fullmatch(key):
                errors["key"] = (
                    "A short name of lower-case letters, numbers and underscores, e.g. beach_house."
                )
            elif action == "add" and existing:
                errors["key"] = "There's already a home with that short name."
            if not home["name"]:
                errors["name"] = "Give the home a name, e.g. the beach house."
            if not URL_RE.fullmatch(home["ha_url"]):
                errors["ha_url"] = "Enter its Home Assistant address, e.g. http://100.64.0.2."
            if home["announce_script"] and not re.fullmatch(r"script\.[a-z0-9_]+", home["announce_script"]):
                errors["announce_script"] = (
                    "A script such as script.phone_attendant_announce, or leave it empty."
                )
            if not errors:
                if not home["announce_script"]:
                    home.pop("announce_script")
                new = [home if h["key"] == key else h for h in listed] if existing else [*listed, home]
                refused = await save_settings({"other_homes": new})
                if refused is None:
                    return redirect("/settings/homes?ok=home-saved")
                errors["_engine"] = refused
        return render(
            request,
            "settings_homes.html",
            session,
            status_code=400,
            s=current,
            homes=homes,
            errors=errors,
            stages=STAGES,
            form_values=dict(form),
        )

    @app.post("/settings/homes/token")
    async def homes_token(request: Request):
        session, form = await require_csrf(request)
        key = str(form.get("key", ""))
        if form.get("action") == "remove":
            await engine.set_home_token(key, None)
            return redirect("/settings/homes?ok=token-removed")
        token = str(form.get("token", "")).strip()
        try:
            await engine.set_home_token(key, token)
        except EngineError as exc:
            if exc.status not in (400, 404):
                raise
            current, homes = await homes_state()
            return render(
                request,
                "settings_homes.html",
                session,
                status_code=400,
                s=current,
                homes=homes,
                errors={f"token_{key}": exc.message},
                stages=STAGES,
            )
        log.info("token set for home %s", key)
        return redirect("/settings/homes?ok=token-saved")

    @app.post("/engine/restart")
    async def engine_restart(request: Request):
        _session, form = await require_csrf(request)
        back = safe_path(form.get("back"), "/health")
        try:
            await engine.restart()
        except EngineError as exc:
            if exc.status != 409:
                raise
            return redirect(back + ("&" if "?" in back else "?") + urlencode({"update_error": exc.message}))
        log.info("engine restart requested")
        return redirect(with_notice(back, "restarting"))

    # --- installing updates (the engine's root updater does the work) -------------------
    @app.post("/updates/install")
    async def updates_install(request: Request):
        _session, form = await require_csrf(request)
        component, version = str(form.get("component", "")), str(form.get("version", ""))
        try:
            checked = model.updates(await engine.updates())
        except EngineError as exc:
            return redirect("/health?" + urlencode({"update_error": exc.message}) + "#updates")
        offered = {
            (c["name"], c["latest"]) for c in checked.get("components", []) if c.get("update_available")
        }
        if (component, version) not in offered:
            msg = "That update isn't on offer: press Check for updates first."
            return redirect("/health?" + urlencode({"update_error": msg}) + "#updates")
        try:
            await engine.install(component, version)
        except EngineError as exc:
            return redirect("/health?" + urlencode({"update_error": exc.message}) + "#updates")
        log.info("install requested: %s %s", component, version)
        return redirect("/health?ok=install-started#install")

    @app.get("/updates/install-status")
    async def updates_install_status(request: Request):
        require_session(request)
        try:
            return model.install_status(await engine.install_status())
        except EngineError:
            return {"state": "unavailable"}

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

    async def approval_phones() -> dict | None:
        """The phones Home Assistant can send an approval to; None when the engine is older than 0.12.1."""
        try:
            got = await engine.approval_services()
        except EngineError as exc:
            if exc.status == 404:
                return None
            return {"list": [], "error": exc.message}
        names = got.get("services") if isinstance(got.get("services"), list) else []
        return {
            "list": sorted({n for n in names if isinstance(n, str) and NOTIFY_RE.fullmatch(n)}),
            "error": "",
        }

    async def voice_page_ctx() -> dict:
        state = await voice_state()
        if state is None:
            return {"v": None, "s": {}, "services": None}
        current, services = await asyncio.gather(engine.settings(), approval_phones())
        return {"v": state, "s": model.settings(current), "services": services}

    @app.get("/voice", response_class=HTMLResponse)
    async def voice_page(request: Request):
        session = require_session(request)
        return render(request, "voice.html", session, errors={}, **await voice_page_ctx())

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
                errors={"_": f"Couldn't start: {exc.message}"},
                **await voice_page_ctx(),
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
            return render(
                request,
                "voice.html",
                session,
                status_code=400,
                errors={person: error},
                **await voice_page_ctx(),
            )
        await engine.voice_pin(person, pin)
        log.info("voice ID: PIN set for %s", person)
        return redirect(with_notice("/voice", "pin-saved"))

    @app.post("/voice/settings")
    async def voice_settings(request: Request):
        session, form = await require_csrf(request)
        current = model.settings(await engine.settings())
        errors: dict[str, str] = {}
        changes: dict[str, Any] = {}
        for key, kind, lo, hi, label in (
            ("voice_threshold", float, 0.2, 0.95, "The match level"),
            ("voice_max_fails", int, 1, 10, "Failed checks allowed"),
            ("voice_enrol_minutes", int, 1, 15, "Set-up wait"),
        ):
            try:
                value = kind(str(form.get(key, "")).strip())
                if not lo <= value <= hi:
                    raise ValueError
                changes[key] = value
            except ValueError:
                errors[key] = f"{label} must be between {lo:g} and {hi:g}."
        # Engine 0.12.1+: the clone defences and phone approval (left out for an older engine).
        for key, kind, lo, hi, label in (
            ("voice_challenge_rounds", int, 1, 3, "Rounds"),
            ("voice_answer_start_within", float, 0, 5, "The time to start answering"),
            ("approval_timeout", int, 15, 120, "The approval wait"),
        ):
            if (
                key not in current or key not in form
            ):  # a form from before these fields keeps them as they are
                continue
            try:
                value = kind(str(form.get(key, "")).strip())
                if not lo <= value <= hi:
                    raise ValueError
                changes[key] = value
            except ValueError:
                errors[key] = f"{label} must be between {lo:g} and {hi:g}."
        # Unticked boxes send nothing, so the form says which ones it showed.
        if "voice_two_factor" in current and "two_factor_shown" in form:
            changes["voice_two_factor"] = [a for a in model.TWO_FACTOR if _as_bool(form, f"two_factor_{a}")]
        if "approval_required" in current and "approval_required_shown" in form:
            changes["approval_required"] = _as_bool(form, "approval_required")
        dial = " ".join(str(form.get("voice_enrol_dial", "")).split())
        if not DIAL_RE.fullmatch(dial):
            errors["voice_enrol_dial"] = "What a house phone dials: digits, * and #."
        changes["voice_enrol_dial"] = dial
        changes = {k: v for k, v in changes.items() if k in current}
        if not errors:
            refused = await save_settings({k: v for k, v in changes.items() if current.get(k) != v})
            if refused is None:
                return redirect("/voice?ok=saved#security")
            errors["_"] = refused
        ctx = await voice_page_ctx()
        return render(
            request,
            "voice.html",
            session,
            status_code=400,
            errors=errors,
            **{**ctx, "s": {**current, **changes}},
        )

    @app.post("/voice/forget")
    async def voice_forget(request: Request):
        _session, form = await require_csrf(request)
        state = await voice_state()
        person = known_person(state, str(form.get("person", "")))
        await engine.voice_forget(person)
        log.info("voice ID: deleted for %s", person)
        return redirect(with_notice("/voice", "voice-forgotten"))

    @app.post("/voice/unlock")
    async def voice_unlock(request: Request):
        _session, form = await require_csrf(request)
        person = known_person(await voice_state(), str(form.get("person", "")))
        await engine.voice_unlock(person)
        log.info("voice ID: unlocked %s", person)
        return redirect(with_notice("/voice", "unlocked"))

    @app.post("/voice/approval")
    async def voice_approval(request: Request):
        """Which phone approves for a person (approval_notify), picked from Home Assistant's phones."""
        session, form = await require_csrf(request)
        ctx = await voice_page_ctx()
        person = known_person(ctx["v"], str(form.get("person", "")))
        service = str(form.get("service", ""))
        current = ctx["s"].get("approval_notify")
        error = ""
        if not isinstance(current, dict) or ctx["services"] is None:
            error = UPDATE_ENGINE
        elif service and service not in ctx["services"]["list"]:
            error = "Pick a phone from the list."
        if not error:
            targets = {k: v for k, v in current.items() if str(k).lower() != person.lower()}
            if service:
                targets[person] = service
            error = await save_settings({"approval_notify": targets} if targets != current else {}) or ""
        if error:
            return render(request, "voice.html", session, status_code=400, errors={"_": error}, **ctx)
        log.info("voice ID: approval phone %s for %s", "set" if service else "removed", person)
        return redirect(with_notice("/voice", "approval-saved"))

    @app.post("/voice/alerts")
    async def voice_alerts(request: Request):
        """Whose phone gets an alert for messages that aren't for someone with their own; "" is off."""
        session, form = await require_csrf(request)
        ctx = await voice_page_ctx()
        if "message_alerts" not in form:  # a disabled select sends nothing: that isn't Off
            return redirect("/voice#alerts")
        person = str(form["message_alerts"])
        error = await save_settings(
            {"message_alerts": person} if person != ctx["s"].get("message_alerts") else {}
        )
        if error:
            return render(request, "voice.html", session, status_code=400, errors={"_": error}, **ctx)
        return redirect("/voice?ok=saved#alerts")

    @app.post("/voice/approval-test")
    async def voice_approval_test(request: Request):
        """A harmless approval request to the person's phone, through the engine's real approval path."""
        session, form = await require_csrf(request)
        person = known_person(await voice_state(), str(form.get("person", "")))
        try:
            got = await engine.approval_test(person)
        except EngineError as exc:
            if exc.status not in (400, 404, 409):
                raise
            message = UPDATE_ENGINE if exc.status == 404 else exc.message
            return render(
                request,
                "voice.html",
                session,
                status_code=400,
                errors={"_": f"Couldn't send the test: {message}"},
                **await voice_page_ctx(),
            )
        result = got.get("result") if got.get("result") in ("approved", "denied", "timeout") else "error"
        log.info("voice ID: test approval for %s: %s", person, result)
        return redirect(with_notice("/voice", f"approval-{result}"))

    # --- security log ------------------------------------------------------------------
    @app.get("/security", response_class=HTMLResponse)
    async def security_page(request: Request):
        session = require_session(request)
        q = request.query_params
        kind = q.get("kind", "") if q.get("kind", "") in model.SECURITY_KINDS else ""
        person = q.get("person", "") if PERSON_RE.match(q.get("person", "")) else ""
        before = int(q["before"]) if MESSAGE_ID_RE.match(q.get("before", "")) else None
        events, note = [], ""
        try:
            events = model.security_events(await engine.security(PAGE_SIZE + 1, before, kind, person))
        except EngineError as exc:
            if exc.status != 404:
                raise
            note = UPDATE_ENGINE
        try:
            state = await voice_state()
        except EngineError:
            state = None
        people = [p["person"] for p in state["people"]] if state else []
        # One more than a page says if there are older events; the next page starts after the last shown.
        older = events[PAGE_SIZE - 1]["id"] if len(events) > PAGE_SIZE else None
        return render(
            request,
            "security.html",
            session,
            events=events[:PAGE_SIZE],
            note=note,
            kinds=model.SECURITY_KINDS,
            detail_labels=model.SECURITY_DETAIL_LABELS,
            timezone=settings.timezone,
            people=people,
            kind=kind,
            person=person,
            before=before,
            older=older,
        )

    # --- learning between calls ---------------------------------------------------------
    async def learning_state() -> dict | None:
        """Caller notes and rules, or None when this engine doesn't learn yet (before 0.4)."""
        try:
            callers, lessons = await asyncio.gather(engine.learning_callers(), engine.lessons())
        except EngineError as exc:
            if exc.status == 404:
                return None
            raise
        return model.learning(callers, lessons)

    async def learning_page(request: Request, session: Session, status_code=200, errors=None, **ctx):
        state = await learning_state()
        current = model.settings(await engine.settings()) if state is not None else {}
        return render(
            request,
            "learning.html",
            session,
            status_code=status_code,
            L=state,
            s=current,
            errors=errors or {},
            **ctx,
        )

    def lesson_id_of(form: dict) -> int:
        raw = str(form.get("id", ""))
        if not raw.isdigit() or len(raw) > 9:
            raise EngineError("Not found on the engine.", 404)
        return int(raw)

    def number_of(form: dict) -> str:
        number = str(form.get("number", "")).strip()
        if not NOTE_NUMBER_RE.fullmatch(number):
            raise EngineError("Not found on the engine.", 404)
        return number

    @app.get("/learning", response_class=HTMLResponse)
    async def learning(request: Request):
        session = require_session(request)
        return await learning_page(request, session)

    @app.post("/learning/note")
    async def learning_note(request: Request):
        session, form = await require_csrf(request)
        number = number_of(form)
        name = " ".join(str(form.get("name", "")).split())
        note = " ".join(str(form.get("note", "")).split())
        if len(name) > 60 or len(note) > 400:
            return await learning_page(
                request, session, 400, {number: "A name is up to 60 characters and a note up to 400."}
            )
        await engine.set_caller_note(number, name, note)
        return redirect(with_notice("/learning#callers", "note-saved"))

    @app.post("/learning/forget")
    async def learning_forget(request: Request):
        _session, form = await require_csrf(request)
        await engine.forget_caller(number_of(form))
        return redirect(with_notice("/learning#callers", "note-forgotten"))

    @app.post("/learning/rule")
    async def learning_rule(request: Request):
        session, form = await require_csrf(request)
        action = str(form.get("action", "add"))
        text = " ".join(str(form.get("text", "")).split())
        try:
            if action == "add":
                if not text:
                    raise EngineError("Write the rule first.", 400)
                await engine.add_lesson(text)
                notice = "rule-added"
            else:
                lid = lesson_id_of(form)
                if action == "approve":
                    await engine.update_lesson(lid, status="approved", **({"text": text} if text else {}))
                    notice = "rule-approved"
                elif action == "reject":
                    await engine.update_lesson(lid, status="rejected")
                    notice = "rule-rejected"
                elif action == "save":
                    await engine.update_lesson(lid, text=text)
                    notice = "rule-saved"
                elif action == "remove":
                    await engine.delete_lesson(lid)
                    notice = "rule-removed"
                else:
                    raise EngineError("Not found on the engine.", 404)
        except EngineError as exc:
            if exc.status != 400:
                raise
            key = "_new" if action == "add" else str(form.get("id", ""))
            return await learning_page(request, session, 400, {key: exc.message}, draft=text)
        log.info("learning: rule %s", action)
        return redirect(with_notice("/learning#rules", notice))

    @app.post("/learning/review")
    async def learning_review(request: Request):
        await require_csrf(request)
        got = await engine.review_lessons()
        found = isinstance(got, dict) and bool(got.get("suggested"))
        return redirect(with_notice("/learning#rules", "review-some" if found else "review-none"))

    @app.post("/learning/settings")
    async def learning_settings(request: Request):
        session, form = await require_csrf(request)
        current = model.settings(await engine.settings())
        changes = {
            "learn_callers": _as_bool(form, "learn_callers"),
            "learn_lessons": _as_bool(form, "learn_lessons"),
        }
        review_time = str(form.get("review_time", "")).strip()
        if not TIME_RE.fullmatch(review_time):
            return await learning_page(request, session, 400, {"review_time": "A time such as 03:30."})
        changes["review_time"] = review_time
        refused = await save_settings(
            {k: v for k, v in changes.items() if k in current and current.get(k) != v}
        )
        if refused:
            return await learning_page(request, session, 400, {"_": refused})
        return redirect(with_notice("/learning#settings", "learning-saved"))

    # --- test calls (engine 0.5+) ----------------------------------------------------
    async def test_call_page(request: Request, session: Session, status_code=200, **ctx):
        try:
            scripts = await engine.test_call_scripts()
        except EngineError as exc:
            if exc.status != 404:
                raise
            scripts = None
        directory = (await engine.settings()).get("directory") or {} if scripts is not None else {}
        people = [n for n in directory.values() if isinstance(n, str) and not n.lower().startswith("the ")]
        return render(
            request,
            "test_call.html",
            session,
            status_code=status_code,
            scripts=scripts,
            people=people,
            directory=directory,
            **ctx,
        )

    @app.get("/test-call", response_class=HTMLResponse)
    async def test_call(request: Request):
        return await test_call_page(request, require_session(request))

    @app.post("/test-call", response_class=HTMLResponse)
    async def test_call_run(request: Request):
        session, form = await require_csrf(request)
        caller = str(form.get("caller", "outside"))
        if caller not in ("outside", "allowlisted", "internal"):
            caller = "outside"
        body: dict = {"caller": caller, "person": str(form.get("person", ""))[:40]}
        own = [line.strip() for line in str(form.get("lines", "")).splitlines() if line.strip()]
        if own:
            body["lines"] = own
        else:
            body["script"] = str(form.get("script", "transfer"))
        if caller == "internal":
            body["extension"] = str(form.get("extension", ""))
        if _as_bool(form, "after_hours"):
            body["after_hours"] = True
        try:
            report = await engine.test_call(**body)
        except EngineError as exc:
            if exc.status not in (400, 409):
                raise
            return await test_call_page(request, session, exc.status, error=exc.message, form=form)
        log.info(
            "test call: %s, %s", body.get("script", "own lines"), report.get("outcome", {}).get("action")
        )
        return await test_call_page(request, session, report=report, form=form)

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
        stats_task = asyncio.create_task(engine.stats(days))  # in parallel with the call scan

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
        data = model.stats(await stats_task)
        per_day = data["per_day"]
        totals = {k: sum(d[k] for d in per_day) for k in ("calls", "messages", "transfers")}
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
        install = None
        call_path = None
        if status is not None:
            # Independent of each other, so ask for them all at once.
            calls = [engine.stats(7), engine.updates(), engine.health()]
            if status.get("updater"):
                calls.append(engine.install_status())
            got = await asyncio.gather(*calls, return_exceptions=True)
            for result in got:
                if isinstance(result, BaseException) and not isinstance(result, EngineError):
                    raise result
            if not isinstance(got[0], EngineError):
                week = model.stats(got[0])
            if isinstance(got[1], EngineError):  # UpdatesUnsupported is one too
                updates_note = got[1].message
            else:
                updates = model.updates(got[1])
            if not (isinstance(got[2], EngineError) and got[2].status == 404):  # 404: before 0.19.0
                call_path = model.health(got[2], status, latency_ms)
            if len(got) > 3 and not isinstance(got[3], EngineError):
                install = model.install_status(got[3])
        return render(
            request,
            "health.html",
            session,
            engine_current=engine_at_least(status, ENGINE_NEEDED),
            install=install,
            status=status,
            error=error,
            week=week,
            updates=updates,
            updates_note=updates_note,
            update_error=request.query_params.get("update_error", "")[:200],
            api_ms=latency_ms,
            call_path=call_path,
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

    # --- native app API ----------------------------------------------------------------
    # JSON for the AI attendant app (iPhone, iPad, Mac). Bearer tokens only, never the cookie,
    # so these routes need no CSRF token: a browser never adds an Authorization header by itself.
    def require_app(request: Request) -> Session:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        session = app_tokens.load(token.strip()) if scheme.lower() == "bearer" else None
        if session is None:
            raise NotAuthenticated()
        return session

    async def json_body(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def bad_request(message: str) -> JSONResponse:
        return JSONResponse({"ok": False, "error": message}, status_code=400)

    @app.post("/api/app/sign-in")
    async def app_sign_in(request: Request):
        client = request.client.host if request.client else "unknown"
        body = await json_body(request)
        wait = limiter.retry_after(client)
        if wait:
            return JSONResponse(
                {"ok": False, "error": "Too many failed sign-ins. Try again later.", "retry_after": wait},
                status_code=429,
                headers={"Retry-After": str(wait)},
            )
        username = str(body.get("username", ""))[:256]
        password = str(body.get("password", ""))[:1024]
        limiter.record_failure(client)  # taken back below if the password is right
        if not await asyncio.to_thread(check_login, settings, username, password):
            log.warning("failed app sign-in for %r from %s", username[:64], client)
            return JSONResponse({"ok": False, "error": "Incorrect username or password."}, status_code=401)
        limiter.record_success(client)
        token, _session = app_tokens.issue(settings.username)
        log.info("app signed in from %s", client)
        return {"ok": True, "token": token, "expires_in": int(app_tokens.max_age_s), "version": __version__}

    @app.post("/api/app/sign-out")
    async def app_sign_out(request: Request):
        app_tokens.revoke(require_app(request))
        return {"ok": True}

    @app.get("/api/app/status")
    async def app_status(request: Request):
        """Engine status for the Health screen, and the unread count for the Messages badge."""
        require_app(request)
        started = time.monotonic()
        error = None
        try:
            status = model.status(await engine.status())
        except EngineError as exc:
            status, error = None, exc.message
        api_ms = (time.monotonic() - started) * 1000
        return {
            "ok": status is not None,
            "error": error,
            "status": status,
            "api_ms": round(api_ms, 1),
            "new_messages": await new_message_count() if status is not None else None,
            "dashboard_version": __version__,
            "contacts_count": len(book.all()),
        }

    @app.get("/api/app/live")
    async def app_live(request: Request):
        require_app(request)
        state = await live_state()
        return {
            "ok": state["engine_ok"],
            "status": state["status"],
            "active": state["active"],
            "recent": state["recent"],
            "new_messages": await new_message_count(),
        }

    @app.get("/api/app/calls")
    async def app_calls(request: Request):
        require_app(request)
        before = request.query_params.get("before", "")
        if before:
            valid_id(before)
        try:
            limit = max(1, min(int(request.query_params.get("limit") or PAGE_SIZE), ENGINE_BATCH))
        except ValueError:
            limit = PAGE_SIZE
        found = await fetch_calls(limit, before or None)
        return {"calls": found, "before": found[-1]["id"] if len(found) >= limit else None}

    @app.get("/api/app/calls/{call_id}")
    async def app_call(request: Request, call_id: str):
        require_app(request)
        call = await load_call(call_id)
        messages = []
        with contextlib.suppress(EngineError):
            messages = [m for m in model.messages(await engine.messages("all")) if m["call_id"] == call["id"]]
        recording_url = (
            f"/api/app/calls/{quote(call['id'], safe='')}/recording" if call["recording"] else None
        )
        return {"call": call, "messages": messages, "recording_url": recording_url}

    @app.get("/api/app/calls/{call_id}/recording")
    async def app_recording(request: Request, call_id: str):
        require_app(request)
        return await serve_recording(request, call_id)

    @app.get("/api/app/messages")
    async def app_messages(request: Request):
        require_app(request)
        status = request.query_params.get("status", "all")
        if status not in MESSAGE_FILTERS:
            return bad_request("status must be new, done or all.")
        items, counts = await message_list(status)
        return {"messages": items, "counts": counts}

    @app.post("/api/app/messages/{message_id}")
    async def app_message_update(request: Request, message_id: str):
        require_app(request)
        status = (await json_body(request)).get("status")
        if status not in ("new", "done"):
            return bad_request("status must be new or done.")
        if not MESSAGE_ID_RE.match(message_id):
            raise EngineError("Not found on the engine.", 404)
        await engine.set_message_status(message_id, status)
        return {"ok": True, "status": status, "new_messages": await new_message_count()}

    @app.get("/api/app/contacts")
    async def app_contacts(request: Request):
        require_app(request)
        state = await lists_state()
        return {
            "contacts": state["people"],
            "allow": state["rows"]["allow"],
            "block": state["rows"]["block"],
            "writable": book.writable,
            "error": book.error,
        }

    @app.post("/api/app/contacts")
    async def app_contact_update(request: Request):
        """{"action": "save" | "remove", "number": ..., "name": ...}"""
        require_app(request)
        error = change_contact(await json_body(request))
        return bad_request(error) if error else {"ok": True}

    @app.post("/api/app/lists/{kind}")
    async def app_list_update(request: Request, kind: str):
        """{"action": "add" | "remove", "number": ..., "name": ...} on the allow or block list."""
        require_app(request)
        if kind not in LIST_KINDS:
            return JSONResponse({"ok": False, "error": "Unknown list."}, status_code=404)
        body = await json_body(request)
        if body.get("action") not in ("add", "remove"):
            return bad_request("action must be add or remove.")
        error = await change_list(kind, body)
        return bad_request(error) if error else {"ok": True}

    @app.get("/api/app/voice")
    async def app_voice(request: Request):
        """Voice ID people (read-only in the app: enrolling and PINs stay on the web)."""
        require_app(request)
        state = await voice_state()
        if state is None:
            return {"enabled": False, "people": [], "enrolment": None}
        return {"enabled": True, "people": state["people"], "enrolment": state["enrolment"]}

    # --- live events -----------------------------------------------------------------
    @app.websocket("/ws/events")
    async def ws_events(ws: WebSocket):
        session = sessions.load(ws.cookies.get(SESSION_COOKIE))
        if session is None or not same_origin(ws):
            # Accept first: a close before accepting is an HTTP 403 that the browser reports as code 1006, so
            # the page would keep reconnecting instead of showing "Signed out".
            await ws.accept()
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

    # An unticked box sends nothing, nor does a page from before the update: the marker tells them apart.
    if known is not None and "away" in known and "away_shown" in form:
        changes["away"] = _as_bool(form, "away")
    if known is not None and "do_not_disturb" in known and "do_not_disturb_shown" in form:
        changes["do_not_disturb"] = [key[4:] for key in form if key.startswith("dnd:")]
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
    for key, label in (
        ("after_hours_weekend_start", "The weekend start"),
        ("after_hours_weekend_end", "The weekend end"),
        ("blocked_summary", "The summary time"),
    ):
        # A page from before the update has no such field: that isn't "clear it".
        if known is not None and key in known and key in form:
            raw = str(form[key]).strip()[:5]
            if raw and not TIME_RE.fullmatch(raw):
                errors[key] = f"{label} must be a time such as 22:00, or empty."
            else:
                changes[key] = raw
    return changes, errors

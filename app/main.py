"""App entry point: logging, request ids, friendly errors, routes, and the static web UI."""
from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.db import init_db, session_scope
from app.logging_setup import request_id_var, setup_logging
from app.routes import auth, health, pos
from app.seed import seed_users
from app.storage import get_storage

STATIC_DIR = Path(__file__).parent / "static"
log = logging.getLogger("app")

# Content-Security-Policy for the app: scripts only from our own origin (no inline <script>, no eval),
# fonts from Google Fonts, no framing by other sites, no plugins. Inline style ATTRIBUTES are allowed
# because the UI templates use a few; they cannot run code.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
# Swagger UI (/api/docs) loads its own script and CSS from a CDN; it gets everything except the CSP.
CSP_EXEMPT = ("/api/docs", "/api/openapi.json")


def apply_security_headers(path: str, headers, is_production: bool) -> None:
    headers["X-Content-Type-Options"] = "nosniff"          # no MIME sniffing (e.g. a PDF treated as HTML)
    headers["Referrer-Policy"] = "same-origin"             # don't leak PO URLs to other sites
    headers["X-Frame-Options"] = "DENY"                    # clickjacking: no one may frame the app
    headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if not path.startswith(CSP_EXEMPT):
        headers["Content-Security-Policy"] = CSP
    if path.startswith("/api/") and "Cache-Control" not in headers:
        headers["Cache-Control"] = "no-store"              # PO data must not sit in shared/browser caches
    if is_production:                                      # HTTPS only from now on (host terminates TLS)
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()  # raises ConfigError (logged, deploy fails) if env vars are wrong
    log.info("starting (env=%s, storage=%s)", settings.app_env, settings.storage_backend)
    try:
        init_db()
        if settings.seed_user_password:
            with session_scope() as db:
                seed_users(db, settings.seed_user_password)
    except Exception:
        # Keep running so /health can report the problem (503) instead of the host showing a dead app.
        log.exception("database initialisation failed")
    get_storage().ensure_bucket()
    yield
    log.info("shutting down")


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.log_level)
    app = FastAPI(title="PEP Brands PO Tool", version="1.0.0", lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:12]
        token = request_id_var.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            # Last line of defence: log the stack trace, show the user a reference, never the trace.
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse(status_code=500, content={
                "error": "Something went wrong on our side. Please try again. "
                         f"If it keeps happening, quote reference {rid}.",
                "request_id": rid,
            })
        ms = (time.perf_counter() - start) * 1000
        if request.url.path != "/health" or response.status_code != 200:
            log.info("%s %s -> %d (%.0f ms)", request.method, request.url.path, response.status_code, ms)
        response.headers["X-Request-ID"] = rid
        apply_security_headers(request.url.path, response.headers, settings.is_production)
        request_id_var.reset(token)
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code >= 500:
            log.error("http %d: %s", exc.status_code, exc.detail)
        msg = exc.detail if isinstance(exc.detail, str) else "Request failed."
        if exc.status_code == 404 and not request.url.path.startswith("/api") and msg == "Not Found":
            msg = "Page not found."
        return JSONResponse(status_code=exc.status_code, content={"error": msg, "request_id": request_id_var.get()},
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        fields = []
        for err in exc.errors():
            loc = [str(p) for p in err.get("loc", []) if p not in ("body", "query", "path")]
            fields.append({"field": ".".join(loc), "message": err.get("msg", "invalid value"), "blocking": True})
        return JSONResponse(status_code=422, content={
            "error": "Some values are missing or invalid.", "field_errors": fields, "request_id": request_id_var.get(),
        })

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        rid = request_id_var.get()
        log.exception("unhandled error: %s", exc)
        return JSONResponse(status_code=500, content={
            "error": f"Something went wrong on our side. Please try again. If it keeps happening, quote reference {rid}.",
            "request_id": rid,
        })

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(pos.router)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()

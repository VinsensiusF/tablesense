import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import settings
from .db import init_db
from .deps import LoginRequired
from .routers import admin, ai, attendance, auth, inventory, kitchen, pos, reports, shifts
from .routers import guest as guest_router
from .routers import sync as sync_router
from .sync import SyncReadOnly
from .web import BASE_DIR, back_to, flash

log = logging.getLogger("tablesense.sync")


def _sync_round() -> dict:
    from sqlmodel import Session

    from . import sync
    from .db import engine

    with Session(engine) as session, sync.http_client() as http:
        return sync.sync_once(session, http)


async def _sync_loop() -> None:
    """Branch server: push local changes and pull menu/staff from HQ, forever."""
    while True:
        if settings.hq_url and settings.node_token:
            result = await run_in_threadpool(_sync_round)
            if result["error"]:
                log.warning("sync failed, will retry: %s", result["error"])
        await asyncio.sleep(max(5, settings.sync_interval_seconds))


def _refund_round() -> int:
    from sqlmodel import Session

    from .db import engine
    from .services import refunds

    with Session(engine) as session:
        return refunds.send_queued(session)


async def _refund_loop() -> None:
    """Send online refunds that are waiting for the internet or the provider to come back."""
    while True:
        await asyncio.sleep(max(10, settings.refund_retry_seconds))
        try:
            await run_in_threadpool(_refund_round)
        except Exception:
            log.exception("refund retry round failed, will try again")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.secret_key == "dev-only-change-me" and not settings.database_url.startswith("sqlite"):
        # The key signs login sessions; a known key would let anyone forge an owner login.
        raise RuntimeError("Set TS_SECRET_KEY to a long random string before running in production.")
    init_db()
    tasks = [asyncio.create_task(_refund_loop())]
    if settings.mode == "node":
        tasks.append(asyncio.create_task(_sync_loop()))
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="TableSense", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    same_site="lax",  # cookie isn't sent on cross-site POSTs, a basic CSRF guard
    https_only=settings.https_only,
    max_age=12 * 60 * 60,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
for module in (auth, pos, kitchen, shifts, admin, inventory, attendance, reports, ai, sync_router, guest_router):
    app.include_router(module.router)


@app.exception_handler(LoginRequired)
async def login_required(request: Request, exc: LoginRequired):
    if request.headers.get("HX-Request"):
        return Response(status_code=200, headers={"HX-Redirect": "/login"})
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(SyncReadOnly)
async def read_only(request: Request, exc: SyncReadOnly):
    """Edits that belong to the other server (HQ vs branch) end up here from any route."""
    flash(request, str(exc), "error")
    back = back_to(request, "/")
    if request.headers.get("HX-Request"):
        return Response(status_code=200, headers={"HX-Redirect": back})
    return RedirectResponse(back, status_code=303)


@app.get("/lang/{code}")
def set_language(code: str, request: Request):
    """Language toggle: remember the choice on this device and go back to the same page."""
    from urllib.parse import urlsplit

    from .i18n import COOKIE, LANGUAGES

    back = urlsplit(request.headers.get("referer", "/"))
    target = (back.path or "/") + (f"?{back.query}" if back.query else "")  # same-site path only
    resp = RedirectResponse(target if target.startswith("/") and not target.startswith("//") else "/", status_code=303)
    if code in LANGUAGES:
        resp.set_cookie(COOKIE, code, max_age=365 * 24 * 3600, samesite="lax")
    return resp


@app.get("/sw.js")
def service_worker():
    # Served from the root so it may control every page.
    return FileResponse(BASE_DIR / "static" / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/offline")
def offline():
    return HTMLResponse((BASE_DIR / "templates" / "offline.html").read_text())


@app.get("/")
def home():
    return RedirectResponse("/pos", status_code=303)


@app.get("/health")
def health():
    return {"status": "ok"}

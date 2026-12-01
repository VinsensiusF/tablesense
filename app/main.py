from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import settings
from .db import init_db
from .deps import LoginRequired
from .routers import admin, ai, attendance, auth, inventory, kitchen, pos, reports, shifts
from .web import BASE_DIR


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="TableSense", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    same_site="lax",  # cookie isn't sent on cross-site POSTs, a basic CSRF guard
    https_only=settings.https_only,
    max_age=12 * 60 * 60,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
for module in (auth, pos, kitchen, shifts, admin, inventory, attendance, reports, ai):
    app.include_router(module.router)


@app.exception_handler(LoginRequired)
async def login_required(request: Request, exc: LoginRequired):
    if request.headers.get("HX-Request"):
        return Response(status_code=200, headers={"HX-Redirect": "/login"})
    return RedirectResponse("/login", status_code=303)


@app.get("/")
def home():
    return RedirectResponse("/pos", status_code=303)


@app.get("/health")
def health():
    return {"status": "ok"}

"""End-to-end tests: a real server, a real browser.

The suite starts uvicorn on a free port against a fresh SQLite file (created through the
Alembic migrations, like production), seeds the demo restaurant, and drives it with
Playwright. QRIS runs on the mock provider, so nothing touches a real payment gateway.

    pip install -r requirements-e2e.txt && python -m playwright install chromium
    pytest e2e
"""
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parent.parent
PINS = {"Owner": "1234", "Rina": "2222", "Budi": "1111", "Kitchen": "3333"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    db = tmp_path_factory.mktemp("e2e") / "tablesense.db"
    env = {**os.environ, "TS_DATABASE_URL": f"sqlite:///{db}", "TS_PAYMENT_PROVIDER": "mock",
           "TS_SECRET_KEY": "e2e-only", "TS_LANGUAGE": "en", "TS_ANTHROPIC_API_KEY": "", "ANTHROPIC_API_KEY": "",
           "TS_SERVICE_CHARGE_RATE": "0", "TS_TAX_RATE": "0.10", "TS_TAX_INCLUSIVE": "false"}
    subprocess.run([sys.executable, "-m", "app.seed", "--owner-pin", "1234", "--demo", "--history-days", "0"],
                   cwd=ROOT, env=env, check=True, capture_output=True)
    port = _free_port()
    log = open(db.parent / "server.log", "w")  # noqa: SIM115
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if proc.poll() is not None:
            raise RuntimeError((db.parent / "server.log").read_text())
        time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("server did not start")
    yield {"url": url, "db": db}
    proc.terminate()
    proc.wait(10)
    log.close()


@pytest.fixture()
def app_url(server) -> str:
    return server["url"]


@pytest.fixture()
def db(server):
    """Read-only peek at the server's database, for things a user would read off paper (a QR code)."""
    conn = sqlite3.connect(server["db"])
    yield conn
    conn.close()


def login(page: Page, app_url: str, who: str) -> None:
    page.goto(f"{app_url}/login")
    page.select_option("select[name=user_id]", label=page.locator("select[name=user_id] option",
                                                                    has_text=who).first.inner_text())
    page.fill("input[name=pin]", PINS[who])
    page.get_by_role("button", name="Log in").click()
    expect(page.locator("header.topbar")).to_contain_text(who)


def ensure_shift(page: Page, app_url: str) -> None:
    page.goto(f"{app_url}/shifts")
    if page.get_by_role("button", name="Open shift").count():
        page.fill("input[name=opening_float]", "500.000")
        page.get_by_role("button", name="Open shift").click()
    expect(page.get_by_role("button", name="Close shift")).to_be_visible()


def open_table(page: Page, app_url: str, table: str) -> int:
    page.goto(f"{app_url}/pos")
    page.locator("button.tile", has_text=table).first.click()
    page.wait_for_url("**/pos/orders/*")
    return int(page.url.rsplit("/", 1)[1])


def add_dish(page: Page, name: str) -> None:
    """Tap a dish tile and wait for the ticket to show it."""
    before = page.locator("#ticket").inner_text()
    page.locator("section.menu button.tile", has_text=name).click()
    expect(page.locator("#ticket")).not_to_have_text(before)

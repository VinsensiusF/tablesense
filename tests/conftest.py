import os

os.environ["TS_DATABASE_URL"] = "sqlite:///:memory:"
os.environ.update(TS_CURRENCY="IDR", TS_CURRENCY_SYMBOL="Rp", TS_CURRENCY_DECIMALS="0", TS_THOUSANDS_SEPARATOR=".",
                  TS_DECIMAL_SEPARATOR=",", TS_TAX_RATE="0.10", TS_TAX_INCLUSIVE="false", TS_SERVICE_CHARGE_RATE="0")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session, SQLModel  # noqa: E402

from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed  # noqa: E402


@pytest.fixture()
def session():
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        seed(s, "1234", demo=True)
        yield s


@pytest.fixture()
def client(session):
    with TestClient(app) as c:
        yield c


def login(client, session, name_prefix, pin):
    from sqlmodel import select

    from app.models import User

    user = session.exec(select(User).where(User.name.startswith(name_prefix))).one()
    r = client.post("/login", data={"user_id": user.id, "pin": pin}, follow_redirects=False)
    assert r.status_code == 303
    return user


@pytest.fixture(autouse=True)
def _reset_pin_lockouts():
    from app.security import pin_throttle

    pin_throttle.__init__()
    yield

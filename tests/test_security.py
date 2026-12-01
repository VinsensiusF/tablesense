from sqlmodel import select

from app.models import User
from app.security import PinThrottle


def test_throttle_locks_after_five_and_doubles():
    now = [0.0]
    t = PinThrottle(clock=lambda: now[0])
    for _ in range(4):
        assert t.failure(1) == 0
    assert t.failure(1) == 300
    assert t.locked_for(1) == 300
    now[0] += 301
    assert t.locked_for(1) == 0
    for _ in range(4):
        t.failure(1)
    assert t.failure(1) == 600  # second lockout doubles
    t.success(1)
    assert t.locked_for(1) == 0 and t.tries_left(1) == 5
    assert t.locked_for(2) == 0  # other accounts unaffected


def test_login_locks_account_even_with_right_pin(client, session):
    owner = session.exec(select(User).where(User.name == "Owner")).one()
    for _ in range(5):
        client.post("/login", data={"user_id": owner.id, "pin": "0000"})
    r = client.post("/login", data={"user_id": owner.id, "pin": "1234"}, follow_redirects=False)
    assert r.headers["location"] == "/login"
    assert "locked" in client.get("/login").text
    # the clock kiosk shares the same lock
    r = client.post("/clock", data={"user_id": owner.id, "pin": "1234", "action": "in"})
    assert "locked" in r.text

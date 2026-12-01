"""Refunded bills send online QRIS money back through the payment provider."""
import json

import pytest
from sqlmodel import select

from app import payments
from app.models import Branch, MenuItem, OrderType, PaymentIntent, PaymentMethod, ProviderRefund, User
from app.services import guest, refunds, shifts
from app.services import orders as svc
from tests.conftest import login


class FakeProvider:
    """Scriptable gateway: each refund call takes the next outcome (an exception or a status)."""

    name = "fake"
    test_mode = True

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def refund(self, intent, key, amount, reason):
        self.calls.append((intent.reference, key, amount))
        out = self.outcomes.pop(0) if self.outcomes else "succeeded"
        if isinstance(out, Exception):
            raise out
        return payments.Refunded(out, f"ref-{len(self.calls)}")


@pytest.fixture(autouse=True)
def _no_provider():
    payments.set_provider(None)
    yield
    payments.set_provider(None)


@pytest.fixture()
def ctx(session):
    branch = session.exec(select(Branch).order_by(Branch.id)).first()
    budi = session.exec(select(User).where(User.name.startswith("Budi"))).one()
    rina = session.exec(select(User).where(User.name.startswith("Rina"))).one()
    nasi = session.exec(select(MenuItem).where(MenuItem.name == "Nasi Goreng Spesial")).one()
    shift = shifts.open_shift(session, branch.id, budi, 100_000)
    return branch, budi, rina, nasi, shift


def _pay_online(session, order, amount, ref):
    intent = PaymentIntent(order_id=order.id, provider="fake", reference=ref, provider_ref=f"qr-{ref}", amount=amount)
    session.add(intent)
    session.commit()
    return guest.mark_paid(session, intent)


def _qris_order(session, ctx, card=0, counter_qr=0):
    branch, budi, rina, nasi, shift = ctx
    order = svc.create_order(session, budi, branch.id, OrderType.takeaway)
    svc.add_item(session, order, nasi, qty=2)  # 99.000 incl. PB1
    if card:
        svc.take_payment(session, order, shift, budi, PaymentMethod.card, card)
    if counter_qr:
        svc.take_payment(session, order, shift, budi, PaymentMethod.qr, counter_qr)
    _pay_online(session, order, order.total - card - counter_qr, f"TS-{order.id}-aa")
    session.refresh(order)
    return order


def test_online_qris_goes_back_automatically_exactly_once(session, ctx):
    fake = FakeProvider("succeeded")
    payments.set_provider(fake)
    order = _qris_order(session, ctx)
    svc.refund_order(session, order, ctx[4], ctx[2], "Cold food")
    [r] = refunds.send_for_order(session, order)
    assert (r.status, r.amount, r.provider_ref) == ("succeeded", 99_000, "ref-1")
    assert fake.calls == [(f"TS-{order.id}-aa", f"rf-TS-{order.id}-aa", 99_000)]
    assert refunds.manual(session, order) == {}  # nothing to hand back by hand
    refunds.send_for_order(session, order)
    assert refunds.send_queued(session) == 0
    assert len(fake.calls) == 1  # never twice


def test_outage_queues_the_refund_and_the_retry_uses_the_same_key(session, ctx):
    fake = FakeProvider(ConnectionError("no internet"), "succeeded")
    payments.set_provider(fake)
    order = _qris_order(session, ctx)
    svc.refund_order(session, order, ctx[4], ctx[2], "Wrong dish")
    [r] = refunds.send_for_order(session, order)
    assert r.status == "queued" and "no internet" in r.error and r.attempts == 1
    assert refunds.send_queued(session) == 1  # the background loop, once the connection is back
    session.refresh(r)
    assert (r.status, r.error, r.attempts) == ("succeeded", "", 2)
    assert fake.calls[0][1] == fake.calls[1][1]  # same idempotency key: the provider can't pay twice


def test_refund_waits_when_the_provider_is_not_set_up(session, ctx):
    payments.set_provider(FakeProvider())
    order = _qris_order(session, ctx)
    payments.set_provider(None)
    svc.refund_order(session, order, ctx[4], ctx[2], "x")
    [r] = refunds.send_for_order(session, order)
    assert r.status == "queued" and "isn't set up" in r.error
    payments.set_provider(FakeProvider())
    refunds.send_queued(session)
    session.refresh(r)
    assert r.status == "succeeded"


def test_rejected_refund_needs_a_person(session, ctx):
    fake = FakeProvider(payments.RefundRejected("Midtrans: refund window has passed"))
    payments.set_provider(fake)
    order = _qris_order(session, ctx)
    svc.refund_order(session, order, ctx[4], ctx[2], "x")
    [r] = refunds.send_for_order(session, order)
    assert r.status == "failed" and "window" in r.error
    assert refunds.send_queued(session) == 0  # not retried blindly
    refunds.mark_done(session, r, ctx[2])
    assert r.status == "succeeded" and "by hand" in r.error and len(fake.calls) == 1


def test_mixed_bill_refunds_online_part_and_lists_the_rest(session, ctx):
    fake = FakeProvider("sent")
    payments.set_provider(fake)
    order = _qris_order(session, ctx, card=40_000, counter_qr=9_000)
    svc.refund_order(session, order, ctx[4], ctx[2], "x")
    [r] = refunds.send_for_order(session, order)
    assert (r.status, r.amount) == ("sent", 50_000)
    assert refunds.manual(session, order) == {"card": 40_000, "qr": 9_000}


def test_receipt_shows_what_went_back_and_the_edc_reminder(client, session, ctx):
    fake = FakeProvider(ConnectionError("down"), payments.RefundRejected("nope"))
    payments.set_provider(fake)
    order = _qris_order(session, ctx, card=40_000)
    login(client, session, "Rina", "2222")
    assert "voided on the EDC terminal" in client.get(f"/pos/orders/{order.id}/receipt").text
    page = client.post(f"/pos/orders/{order.id}/refund", data={"reason": "Wrong table"}).text
    assert "waiting to be sent" in page and "EDC terminal" in page and "Rp 40.000" in page
    r = session.exec(select(ProviderRefund)).one()
    page = client.post(f"/pos/orders/{order.id}/refunds/{r.id}/retry").text
    assert "the provider refused it" in page and "nope" in page
    page = client.post(f"/pos/orders/{order.id}/refunds/{r.id}/done").text
    assert "Returned by hand" in page and "Try again" not in page
    client.post("/logout")
    login(client, session, "Budi", "1111")
    assert client.post(f"/pos/orders/{order.id}/refunds/{r.id}/retry", follow_redirects=False).status_code == 403


def test_hq_leaves_a_branch_servers_refunds_to_that_server(session, ctx):
    payments.set_provider(FakeProvider(ConnectionError("down")))
    order = _qris_order(session, ctx)
    svc.refund_order(session, order, ctx[4], ctx[2], "x")
    refunds.send_for_order(session, order)
    branch = ctx[0]
    branch.node_token_hash = "paired"
    session.add(branch)
    session.commit()
    fake = FakeProvider()
    payments.set_provider(fake)
    assert refunds.send_queued(session) == 0 and fake.calls == []


# ----------------------------------------------------------------- real gateway request shapes


class FakeHTTP:
    def __init__(self, responses):
        self.responses, self.calls = responses, []

    def post(self, url, json=None, headers=None):
        self.calls.append(("POST", url, json, headers))
        return self.responses.pop(0)

    def get(self, url):
        self.calls.append(("GET", url, None, None))
        return self.responses.pop(0)


class Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.text = data, status, json.dumps(data)

    def json(self):
        return self._data


INTENT = PaymentIntent(order_id=1, provider="x", reference="TS-7-ab", provider_ref="qr_123", amount=99_000)


def test_midtrans_refund_request_and_answers():
    http = FakeHTTP([Resp({"status_code": "200", "refund_chargeback_id": 42}),
                     Resp({"status_code": "406", "status_message": "Duplicate refund ID"}),
                     Resp({"status_code": "414", "status_message": "invalid amount"}),
                     Resp({"status_code": "503"}, status=503)])
    mt = payments.MidtransProvider("SB-Mid-server-xyz", production=False, http=http)
    assert mt.refund(INTENT, "rf-TS-7-ab", 99_000, "Cold food") == payments.Refunded("succeeded", "42")
    _, url, body, _ = http.calls[0]
    assert url == "https://api.sandbox.midtrans.com/v2/TS-7-ab/refund"
    assert body == {"refund_key": "rf-TS-7-ab", "amount": 99_000, "reason": "Cold food"}
    assert mt.refund(INTENT, "rf-TS-7-ab", 99_000, "x").status == "succeeded"  # earlier attempt landed
    with pytest.raises(payments.RefundRejected, match="invalid amount"):
        mt.refund(INTENT, "rf-TS-7-ab", 99_000, "x")
    with pytest.raises(payments.PaymentError) as exc:
        mt.refund(INTENT, "rf-TS-7-ab", 99_000, "x")
    assert not isinstance(exc.value, payments.RefundRejected)  # temporary: retried later


def test_xendit_refund_request_and_answers():
    http = FakeHTTP([Resp({"data": [{"id": "qrpy_1", "status": "SUCCEEDED", "amount": 99_000}]}),
                     Resp({"id": "qrrf_1", "status": "PENDING"}),
                     Resp({"data": [{"id": "qrpy_1", "status": "SUCCEEDED", "amount": 120_000}]})])
    xe = payments.XenditProvider("xnd_development_abc", "cb", http=http)
    assert xe.refund(INTENT, "rf-TS-7-ab", 99_000, "Cold food") == payments.Refunded("sent", "qrrf_1")
    assert http.calls[0][1] == "https://api.xendit.co/qr_codes/qr_123/payments"
    _, url, body, headers = http.calls[1]
    assert url == "https://api.xendit.co/qr_codes/payments/qrpy_1/refunds"
    assert body == {"amount": 99_000, "reason": "Cold food"} and headers == {"idempotency-key": "rf-TS-7-ab"}
    with pytest.raises(payments.RefundRejected, match="in full"):
        xe.refund(INTENT, "rf-TS-7-ab", 99_000, "x")

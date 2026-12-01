"""Online QRIS payments through a payment gateway.

One small interface, three implementations:
- mock: for development and demos. Never takes real money; a "simulate payment" button
  marks it paid. Only active when TS_PAYMENT_PROVIDER=mock.
- midtrans: Core API charge with payment_type "qris".
- xendit: QR Codes API (dynamic QRIS).

Payment status is confirmed by the gateway's webhook *or* by polling its status API,
so it also works on a branch server that the internet can't reach.

Refunds go back through the same gateway (see app/services/refunds.py). Each refund call
carries our own refund key, so repeating a call after a timeout can't pay the guest twice.
"""
import base64
import hashlib
import hmac
import json
from dataclasses import dataclass

from .config import settings


class PaymentError(Exception):
    pass


class RefundRejected(PaymentError):
    """The provider answered and said no. Retrying the same call won't help; a person has to look."""


@dataclass
class Refunded:
    status: str  # "succeeded", or "sent" when the provider is still processing it
    provider_ref: str = ""


@dataclass
class Created:
    provider_ref: str
    qr_string: str


def _major(amount: int) -> int | float:
    """Gateways want normal currency units (IDR has no decimals)."""
    return amount if settings.currency_decimals == 0 else amount / 10 ** settings.currency_decimals


class MockProvider:
    name = "mock"
    test_mode = True

    def create(self, reference: str, amount: int) -> Created:
        # Looks like a QRIS payload but isn't payable by any app.
        return Created(provider_ref=f"mock-{reference}", qr_string=f"00020101021226TESTONLY{reference}5303360540{amount}")

    def status(self, intent) -> str:
        return intent.status

    def parse_webhook(self, headers: dict, body: bytes) -> tuple[str, str]:
        raise PaymentError("The mock provider has no webhooks; use the simulate button")

    def refund(self, intent, key: str, amount: int, reason: str) -> Refunded:
        return Refunded("succeeded", f"mock-{key}")


class MidtransProvider:
    name = "midtrans"
    test_mode = False

    def __init__(self, server_key: str, production: bool, http=None):
        self.key = server_key
        self.base = "https://api.midtrans.com" if production else "https://api.sandbox.midtrans.com"
        self.test_mode = not production
        self.http = http

    def _client(self):
        import httpx

        auth = base64.b64encode(f"{self.key}:".encode()).decode()
        return self.http or httpx.Client(timeout=15, headers={"Authorization": f"Basic {auth}",
                                                              "Accept": "application/json"})

    def create(self, reference: str, amount: int) -> Created:
        body = {"payment_type": "qris", "transaction_details": {"order_id": reference, "gross_amount": _major(amount)}}
        r = self._client().post(f"{self.base}/v2/charge", json=body)
        data = r.json()
        if str(data.get("status_code")) not in ("200", "201"):
            raise PaymentError(f"Midtrans: {data.get('status_message', r.text[:200])}")
        qr = data.get("qr_string") or ""
        if not qr:
            raise PaymentError("Midtrans didn't return a QR string")
        return Created(provider_ref=data.get("transaction_id", ""), qr_string=qr)

    @staticmethod
    def _map(status: str) -> str:
        return {"settlement": "paid", "capture": "paid", "expire": "expired", "cancel": "failed",
                "deny": "failed", "failure": "failed"}.get(status, "pending")

    def status(self, intent) -> str:
        r = self._client().get(f"{self.base}/v2/{intent.reference}/status")
        return self._map(r.json().get("transaction_status", ""))

    def parse_webhook(self, headers: dict, body: bytes) -> tuple[str, str]:
        data = json.loads(body)
        expected = hashlib.sha512((str(data.get("order_id", "")) + str(data.get("status_code", "")) +
                                   str(data.get("gross_amount", "")) + self.key).encode()).hexdigest()
        if not hmac.compare_digest(expected, str(data.get("signature_key", ""))):
            raise PaymentError("Bad Midtrans signature")
        return data["order_id"], self._map(data.get("transaction_status", ""))

    def refund(self, intent, key: str, amount: int, reason: str) -> Refunded:
        """Refund Transaction API. QRIS refunds are accepted for a limited window after payment
        (7 to 365 days depending on the guest's app); after that Midtrans rejects them."""
        body = {"refund_key": key, "amount": _major(amount), "reason": reason[:255]}
        r = self._client().post(f"{self.base}/v2/{intent.reference}/refund", json=body)
        if r.status_code >= 500:
            raise PaymentError(f"Midtrans is unavailable (HTTP {r.status_code})")
        data = r.json()
        code = str(data.get("status_code", ""))
        if code == "200":
            return Refunded("succeeded", str(data.get("refund_chargeback_id", "")))
        if code == "406":  # "Duplicate refund ID": an earlier attempt with this key already went through
            return Refunded("succeeded", "")
        if code.startswith("5"):
            raise PaymentError(f"Midtrans: {data.get('status_message', 'temporary error')}")
        raise RefundRejected(f"Midtrans: {data.get('status_message', r.text[:200])}")


class XenditProvider:
    name = "xendit"
    test_mode = False

    def __init__(self, secret_key: str, callback_token: str, http=None):
        self.key = secret_key
        self.callback_token = callback_token
        self.test_mode = secret_key.startswith("xnd_development")
        self.http = http

    def _client(self):
        import httpx

        auth = base64.b64encode(f"{self.key}:".encode()).decode()
        return self.http or httpx.Client(timeout=15, headers={"Authorization": f"Basic {auth}",
                                                              "api-version": "2022-07-31"})

    def create(self, reference: str, amount: int) -> Created:
        body = {"reference_id": reference, "type": "DYNAMIC", "currency": settings.currency, "amount": _major(amount)}
        r = self._client().post("https://api.xendit.co/qr_codes", json=body)
        data = r.json()
        if r.status_code >= 300 or not data.get("qr_string"):
            raise PaymentError(f"Xendit: {data.get('message', r.text[:200])}")
        return Created(provider_ref=data["id"], qr_string=data["qr_string"])

    def status(self, intent) -> str:
        r = self._client().get(f"https://api.xendit.co/qr_codes/{intent.provider_ref}/payments")
        payments = r.json().get("data", []) if r.status_code < 300 else []
        return "paid" if any(p.get("status") == "SUCCEEDED" for p in payments) else "pending"

    def parse_webhook(self, headers: dict, body: bytes) -> tuple[str, str]:
        if not self.callback_token or not hmac.compare_digest(headers.get("x-callback-token", ""),
                                                              self.callback_token):
            raise PaymentError("Bad Xendit callback token")
        data = json.loads(body).get("data", {})
        status = {"SUCCEEDED": "paid", "FAILED": "failed"}.get(data.get("status", ""), "pending")
        return data["reference_id"], status

    def refund(self, intent, key: str, amount: int, reason: str) -> Refunded:
        """QR Codes refund API. Xendit refunds QRIS in full only, within its refund window, and
        not for every issuing bank; anything else is rejected and must be paid back by transfer."""
        client = self._client()
        r = client.get(f"https://api.xendit.co/qr_codes/{intent.provider_ref}/payments")
        if r.status_code >= 500:
            raise PaymentError(f"Xendit is unavailable (HTTP {r.status_code})")
        paid = [p for p in (r.json().get("data", []) if r.status_code < 300 else []) if p.get("status") == "SUCCEEDED"]
        if not paid:
            raise RefundRejected("Xendit has no successful payment for this QR code")
        payment = paid[0]
        if payment.get("amount") is not None and _major(amount) != payment["amount"]:
            raise RefundRejected("Xendit only refunds QRIS payments in full")
        r = client.post(f"https://api.xendit.co/qr_codes/payments/{payment['id']}/refunds",
                        json={"amount": _major(amount), "reason": reason[:255]}, headers={"idempotency-key": key})
        if r.status_code >= 500:
            raise PaymentError(f"Xendit is unavailable (HTTP {r.status_code})")
        data = r.json()
        if r.status_code >= 300 or data.get("status") == "FAILED":
            raise RefundRejected(f"Xendit: {data.get('message') or data.get('failure_code') or r.text[:200]}")
        return Refunded("succeeded" if data.get("status") == "SUCCEEDED" else "sent", data.get("id", ""))


_override = None


def set_provider(provider) -> None:
    """Tests inject a provider here."""
    global _override
    _override = provider


def provider():
    if _override is not None:
        return _override
    name = settings.payment_provider.strip().lower()
    if name == "mock":
        return MockProvider()
    if name == "midtrans" and settings.midtrans_server_key:
        return MidtransProvider(settings.midtrans_server_key, settings.midtrans_production)
    if name == "xendit" and settings.xendit_secret_key:
        return XenditProvider(settings.xendit_secret_key, settings.xendit_callback_token)
    return None

"""Sending refunded money back to the guest.

A bill's refund (services/orders.refund_order) fixes TableSense's books. This module makes
the money move too, where software can move it:

- QRIS paid online through Midtrans or Xendit: refunded automatically through the same
  provider. Each online payment gets one ProviderRefund row, written in the same transaction
  as the bill's refund, so it can't be lost. It is then sent; if the internet or the provider
  is down it stays "queued" and a background loop retries it, like a letter waiting in the
  outbox until the post office opens. The row's refund_key is sent as the provider's
  idempotency key, so a retry after a lost answer can't refund twice.
- Everything else can't be automated and becomes a reminder for the manager: cash comes from
  the drawer, card payments must be voided on the bank's EDC terminal (it isn't connected to
  any outside software), and QR payments taken at the counter (a printed QRIS stand, not
  through the provider) must be returned by transfer.

Single writer: on HQ, refunds of a branch that runs its own on-site server are left to that
server, the same rule as every other transaction (see app/sync.py).
"""
from datetime import datetime, timezone

from sqlmodel import Session, select

from .. import payments
from ..models import Branch, Order, Payment, PaymentIntent, PaymentMethod, ProviderRefund, User

OPEN = ("queued", "sent")


def plan(session: Session, order: Order, user: User | None, reason: str) -> list[ProviderRefund]:
    """Queue a full refund of every online payment on the bill. Caller commits."""
    planned = []
    intents = session.exec(select(PaymentIntent).where(PaymentIntent.order_id == order.id,
                                                       PaymentIntent.status == "paid")).all()
    for intent in intents:
        exists = session.exec(select(ProviderRefund.id).where(ProviderRefund.intent_id == intent.id)).first()
        if exists:
            continue
        r = ProviderRefund(order_id=order.id, intent_id=intent.id, provider=intent.provider,
                           refund_key=f"rf-{intent.reference}"[:64], amount=intent.amount,
                           reason=f"Refund of order #{order.id}: {reason}"[:255],
                           user_id=user.id if user else None)
        session.add(r)
        planned.append(r)
    return planned


def for_order(session: Session, order: Order) -> list[ProviderRefund]:
    return list(session.exec(select(ProviderRefund).where(ProviderRefund.order_id == order.id)
                             .order_by(ProviderRefund.id)).all())


def manual(session: Session, order: Order) -> dict[str, int]:
    """What a person still has to give back by hand, per channel (amount and tip)."""
    out = {"cash": 0, "card": 0, "qr": 0, "transfer": 0}
    for p in session.exec(select(Payment).where(Payment.order_id == order.id, Payment.amount > 0)).all():
        if p.method == PaymentMethod.qr and p.user_id is None:
            continue  # paid online by the guest: the provider refund covers it
        out[p.method.value] += p.amount + p.tip
    return {k: v for k, v in out.items() if v}


def _writable_here(session: Session, r: ProviderRefund) -> bool:
    from ..sync import role_of

    if role_of(session) != "hq":
        return True
    order = session.get(Order, r.order_id)
    branch = session.get(Branch, order.branch_id) if order else None
    return not (branch and branch.node_token_hash)


def send(session: Session, r: ProviderRefund) -> ProviderRefund:
    """One attempt. Never raises for provider trouble: the outcome is written on the row."""
    session.refresh(r, with_for_update=True)  # the retry loop and a manager's tap can meet here
    if r.status != "queued" or not _writable_here(session, r):
        return r
    provider = payments.provider()
    now = datetime.now(timezone.utc)
    r.attempts += 1
    r.last_attempt_at = now
    if provider is None or provider.name != r.provider:
        r.error = f"{r.provider} isn't set up on this server; it will be sent once it is"
    else:
        intent = session.get(PaymentIntent, r.intent_id)
        try:
            result = provider.refund(intent, r.refund_key, r.amount, r.reason)
        except payments.RefundRejected as exc:
            r.status, r.error = "failed", str(exc)
        except Exception as exc:  # network down, timeout, provider 5xx: try again later
            r.error = f"Couldn't reach {r.provider}, will retry: {exc}"[:500]
        else:
            r.status, r.provider_ref, r.error = result.status, result.provider_ref, ""
            if result.status == "succeeded":
                r.completed_at = now
    session.add(r)
    session.commit()
    return r


def send_for_order(session: Session, order: Order) -> list[ProviderRefund]:
    return [send(session, r) for r in for_order(session, order) if r.status == "queued"]


def retry(session: Session, r: ProviderRefund) -> ProviderRefund:
    """A manager asks to try again, e.g. after fixing the provider settings."""
    if r.status == "failed":
        r.status = "queued"
        session.add(r)
        session.commit()
    return send(session, r)


def mark_done(session: Session, r: ProviderRefund, user: User) -> ProviderRefund:
    """The manager paid it back another way (dashboard, transfer): stop retrying."""
    if r.status in ("queued", "failed"):
        r.status = "succeeded"
        r.error = f"Returned by hand, confirmed by {user.name}"
        r.completed_at = datetime.now(timezone.utc)
        session.add(r)
        session.commit()
    return r


def send_queued(session: Session, limit: int = 50) -> int:
    """Background loop: retry every queued refund. Returns how many were tried."""
    queued = session.exec(select(ProviderRefund).where(ProviderRefund.status == "queued")
                          .order_by(ProviderRefund.id).limit(limit)).all()
    tried = 0
    for r in queued:
        if _writable_here(session, r):
            send(session, r)
            tried += 1
    return tried


"""Database tables. Money columns are integers in minor units (see app/money.py)."""
from datetime import date, datetime, time, timezone
from decimal import Decimal
from enum import Enum
from uuid import uuid4

import sqlalchemy as sa
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return uuid4().hex


def new_qr_token() -> str:
    import secrets

    return secrets.token_urlsafe(9)


class Synced(SQLModel):
    """Rows that travel between a branch's on-site server and HQ. Integer ids are local
    to each database; the uuid is the shared identity (see app/sync.py)."""

    uuid: str = Field(default_factory=new_uuid, unique=True, index=True, max_length=32)


class Role(str, Enum):
    owner = "owner"
    manager = "manager"
    cashier = "cashier"
    kitchen = "kitchen"


class OrderType(str, Enum):
    dine_in = "dine_in"
    takeaway = "takeaway"
    delivery = "delivery"


class OrderStatus(str, Enum):
    open = "open"
    paid = "paid"
    void = "void"
    refunded = "refunded"  # was paid; the money went back to the guest


class KitchenStatus(str, Enum):
    new = "new"  # on the ticket, not yet sent
    sent = "sent"  # cooking
    ready = "ready"  # ready to serve


class PaymentMethod(str, Enum):
    cash = "cash"
    card = "card"
    qr = "qr"  # QR / e-wallet
    transfer = "transfer"


class Branch(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    address: str = ""
    active: bool = True
    # Set when the branch runs its own on-site server (TS_MODE=node). HQ then treats the
    # branch's sales, stock and attendance as read-only: the branch server is their only writer.
    node_token_hash: str | None = None


class User(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    role: Role
    pin_hash: str
    # None = can work in every branch (typical for the owner)
    branch_id: int | None = Field(default=None, foreign_key="branch.id")
    hourly_rate: int = 0  # minor units, for labor-cost reports
    active: bool = True


class Category(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    sort_order: int = 0


class MenuItem(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    category_id: int = Field(foreign_key="category.id")
    price: int  # minor units
    active: bool = True
    # Food cost % this dish should stay under; None = use TS_TARGET_FOOD_COST_PCT.
    target_food_cost_pct: float | None = None


class Modifier(Synced, table=True):
    """An add-on for a menu item, e.g. 'Extra cheese' (+1.00) or 'No onion' (0)."""

    id: int | None = Field(default=None, primary_key=True)
    menu_item_id: int = Field(foreign_key="menuitem.id")
    name: str
    price_delta: int = 0


class DiningTable(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id")
    name: str
    seats: int = 4
    # Secret in the table's QR code (guests order at /t/<token>). Regenerate to retire printed codes.
    qr_token: str | None = Field(default_factory=new_qr_token, index=True)


class Shift(Synced, table=True):
    """A cash-drawer session. One open shift per branch at a time."""

    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id")
    opened_by: int = Field(foreign_key="user.id")
    opened_at: datetime = Field(default_factory=utcnow)
    opening_float: int = 0
    closed_by: int | None = Field(default=None, foreign_key="user.id")
    closed_at: datetime | None = None
    expected_cash: int | None = None
    counted_cash: int | None = None


class Order(Synced, table=True):
    # A table holds one open bill. Enforced by the database too, so two tills (or a till and a
    # guest's QR order) opening the same table at the same instant can't create a second bill.
    __table_args__ = (
        sa.Index("uq_order_open_table", "table_id", unique=True,
                 sqlite_where=sa.text("status = 'open'"), postgresql_where=sa.text("status = 'open'")),
    )

    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id")
    table_id: int | None = Field(default=None, foreign_key="diningtable.id")
    user_id: int | None = Field(default=None, foreign_key="user.id")  # None = guest QR order
    source: str = "pos"  # "pos" or "qr"
    order_type: OrderType = OrderType.dine_in
    status: OrderStatus = OrderStatus.open
    guests: int = 1
    note: str = ""
    discount: int = 0  # manual discount a manager typed in
    # Campaigns (app/services/campaigns.py), recalculated while the bill is open and frozen once it closes.
    promo_discount: int = 0
    promo_codes: str = ""  # codes entered on this bill, comma-separated, upper-case
    promo_ids: str = ""  # ",uuid,uuid," of campaigns applied, for usage limits and reports
    promo_detail: str = ""  # JSON list of {"uuid", "name", "amount", "code"} as shown on the receipt
    subtotal: int = 0
    service_charge: int = 0
    tax: int = 0
    total: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    closed_at: datetime | None = None
    void_reason: str = ""
    refunded_at: datetime | None = None
    refunded_by: int | None = Field(default=None, foreign_key="user.id")
    refund_reason: str = ""


class OrderItem(Synced, table=True):
    """A ticket line. Name and price are copied from the menu at order time,
    so later menu edits never rewrite past sales."""

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    menu_item_id: int = Field(foreign_key="menuitem.id")
    name: str
    modifiers: str = ""
    modifier_ids: str = ""  # comma-separated Modifier ids, used for stock deduction
    unit_price: int
    qty: int = 1
    note: str = ""
    kitchen_status: KitchenStatus = KitchenStatus.new
    added_at: datetime = Field(default_factory=utcnow)  # a happy hour applies to what was ordered during it
    # Ingredient cost of one unit (dish + modifiers) at the moment it was paid. Snapshotted
    # like the price, so a later price rise never rewrites this sale's margin.
    unit_cost: int | None = None


class Payment(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    shift_id: int = Field(foreign_key="shift.id", index=True)
    user_id: int | None = Field(default=None, foreign_key="user.id")  # None = paid online by the guest
    method: PaymentMethod
    amount: int  # applied to the bill
    tendered: int = 0  # cash handed over
    change: int = 0
    tip: int = 0  # paid on top of the bill, shared with staff (see services/gratuity.py)
    created_at: datetime = Field(default_factory=utcnow)


class PaymentIntent(Synced, table=True):
    """An online (QRIS) payment request sent to a payment provider."""

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    provider: str
    reference: str = Field(index=True, unique=True, max_length=64)  # our id, sent to the provider
    provider_ref: str = ""
    amount: int
    status: str = "pending"  # pending, paid, expired, failed
    qr_string: str = ""
    note: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    paid_at: datetime | None = None



class ProviderRefund(Synced, table=True):
    """Money sent back to a guest through the payment provider that took it (QRIS online).

    Created in the same transaction as the bill's refund, then sent to the provider. Like an
    outbox entry, it survives a crash or an internet outage and is retried until the provider
    answers. refund_key is our idempotency key: the provider treats a repeat as the same refund.
    """

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    intent_id: int = Field(foreign_key="paymentintent.id", index=True)
    provider: str
    refund_key: str = Field(unique=True, max_length=64)
    amount: int
    reason: str = ""
    status: str = "queued"  # queued (to send or retry), sent (provider processing), succeeded, failed
    provider_ref: str = ""
    error: str = ""
    attempts: int = 0
    user_id: int | None = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)
    last_attempt_at: datetime | None = None
    completed_at: datetime | None = None

# ---------------------------------------------------------------- inventory
#
# Stock is a ledger: every change (sale, purchase, waste, count, transfer) is a
# StockMovement row, and "on hand" is the sum of movements per branch. Like a bank
# statement, the balance can always be explained line by line and never drifts.


class Supplier(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    phone: str = ""
    email: str = ""
    note: str = ""
    active: bool = True


class Ingredient(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    unit: str = "kg"  # kg, l, pcs, ...; recipes use the same unit (0.15 kg)
    # Weighted-average cost of one unit, in currency minor units (fractions allowed).
    unit_cost: Decimal = Field(default=Decimal(0), max_digits=16, decimal_places=4)
    # Price per unit on the most recent delivery. Leads the average when prices move.
    last_cost: Decimal = Field(default=Decimal(0), max_digits=16, decimal_places=4)
    reorder_level: Decimal = Field(default=Decimal(0), max_digits=14, decimal_places=3)  # alert at or below
    par_level: Decimal = Field(default=Decimal(0), max_digits=14, decimal_places=3)  # restock up to
    supplier_id: int | None = Field(default=None, foreign_key="supplier.id")
    active: bool = True


class RecipeLine(Synced, table=True):
    """How much of an ingredient one portion uses. Belongs to a menu item, or to a
    modifier (e.g. 'Extra shot' uses 0.009 kg coffee)."""

    id: int | None = Field(default=None, primary_key=True)
    menu_item_id: int | None = Field(default=None, foreign_key="menuitem.id", index=True)
    modifier_id: int | None = Field(default=None, foreign_key="modifier.id", index=True)
    ingredient_id: int = Field(foreign_key="ingredient.id")
    quantity: Decimal = Field(max_digits=14, decimal_places=3)


class MovementReason(str, Enum):
    sale = "sale"
    purchase = "purchase"
    waste = "waste"
    count = "count"  # correction after a physical stock count
    transfer_in = "transfer_in"
    transfer_out = "transfer_out"
    opening = "opening"


class StockMovement(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id", index=True)
    ingredient_id: int = Field(foreign_key="ingredient.id", index=True)
    change: Decimal = Field(max_digits=14, decimal_places=3)  # + in, - out
    reason: MovementReason
    unit_cost: Decimal = Field(default=Decimal(0), max_digits=16, decimal_places=4)
    order_id: int | None = Field(default=None, foreign_key="order.id")
    purchase_order_id: int | None = Field(default=None, foreign_key="purchaseorder.id")
    user_id: int | None = Field(default=None, foreign_key="user.id")
    note: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class IngredientCostChange(Synced, table=True):
    """Price history: one row per received delivery line."""

    id: int | None = Field(default=None, primary_key=True)
    ingredient_id: int = Field(foreign_key="ingredient.id", index=True)
    branch_id: int = Field(foreign_key="branch.id")
    purchase_order_id: int | None = Field(default=None, foreign_key="purchaseorder.id")
    purchase_price: Decimal = Field(max_digits=16, decimal_places=4)  # this delivery, per unit
    old_avg: Decimal = Field(max_digits=16, decimal_places=4)
    new_avg: Decimal = Field(max_digits=16, decimal_places=4)
    created_at: datetime = Field(default_factory=utcnow)


class POStatus(str, Enum):
    draft = "draft"
    ordered = "ordered"
    received = "received"
    cancelled = "cancelled"


class PurchaseOrder(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id")
    supplier_id: int = Field(foreign_key="supplier.id")
    status: POStatus = POStatus.draft
    note: str = ""
    created_by: int = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)
    received_at: datetime | None = None


class PurchaseOrderLine(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    purchase_order_id: int = Field(foreign_key="purchaseorder.id", index=True)
    ingredient_id: int = Field(foreign_key="ingredient.id")
    quantity: Decimal = Field(max_digits=14, decimal_places=3)
    line_cost: int = 0  # total for this line, minor units


# --------------------------------------------------------------- attendance
#
# Times are stored in UTC and shown in the restaurant's timezone (TS_TIMEZONE).


class TimeEntry(Synced, table=True):
    """One clock-in to clock-out stretch of work."""

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    branch_id: int = Field(foreign_key="branch.id", index=True)
    clock_in: datetime = Field(default_factory=utcnow, index=True)
    clock_out: datetime | None = None
    note: str = ""
    edited_by: int | None = Field(default=None, foreign_key="user.id")
    edit_reason: str = ""


class BreakEntry(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    time_entry_id: int = Field(foreign_key="timeentry.id", index=True)
    start: datetime = Field(default_factory=utcnow)
    end: datetime | None = None


class ScheduledShift(Synced, table=True):
    """A rostered shift in local time. end < start means it ends after midnight."""

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    branch_id: int = Field(foreign_key="branch.id", index=True)
    day: date = Field(index=True)
    start: time
    end: time
    note: str = ""


# ----------------------------------------------------------------- expenses


class AuditKind(str, Enum):
    void = "void"
    discount = "discount"
    removed_after_send = "removed_after_send"  # a line the kitchen already had was taken off the bill
    cash_variance = "cash_variance"
    refund = "refund"  # a paid bill refunded (manager-approved)


class AuditEvent(Synced, table=True):
    """Sensitive till actions, for the loss-prevention report. Append-only."""

    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id", index=True)
    kind: AuditKind
    user_id: int | None = Field(default=None, foreign_key="user.id")  # who did it
    staff_id: int | None = Field(default=None, foreign_key="user.id")  # whose bill / drawer it was
    order_id: int | None = Field(default=None, foreign_key="order.id")
    shift_id: int | None = Field(default=None, foreign_key="shift.id")
    amount: int = 0  # value involved, minor units (negative = cash short)
    note: str = ""
    created_at: datetime = Field(default_factory=utcnow, index=True)


# --------------------------------------------------------------- campaigns

class RewardKind(str, Enum):
    percent_off = "percent_off"  # value = percent
    amount_off = "amount_off"  # value = amount off each eligible item, or off the bill if the scope is the whole menu
    fixed_price = "fixed_price"  # value = price each eligible item sells for
    buy_x_get_y = "buy_x_get_y"  # buy buy_qty, get get_qty of the cheapest at value% off (100 = free)
    bundle = "bundle"  # any buy_qty eligible items for a total of value


class Campaign(Synced, table=True):
    """A promotion an owner configures: happy hour, promo code, buy-one-get-one, combo price...

    Empty filters mean "any". Lists are comma-separated ids or names, so the row syncs as-is.
    Uses are counted from the bills that got it, so branch servers never write to this
    (HQ-owned) row."""

    id: int | None = Field(default=None, primary_key=True)
    name: str
    active: bool = True
    # when
    starts_on: date | None = None
    ends_on: date | None = None  # inclusive
    days: str = "0123456"  # weekday digits, 0 = Monday
    start_time: time | None = None  # None = all day; end < start runs past midnight
    end_time: time | None = None
    # where and what
    branch_ids: str = ""
    order_types: str = ""  # dine_in,takeaway,delivery
    category_ids: str = ""
    item_ids: str = ""
    # reward
    reward: RewardKind = RewardKind.percent_off
    value: int = 0
    buy_qty: int = 0
    get_qty: int = 0
    max_discount: int = 0  # cap per bill; 0 = none
    # conditions and limits
    min_spend: int = 0
    code: str = Field(default="", index=True, max_length=32)  # required promo code, upper-case; "" = automatic
    max_uses: int = 0  # bills; 0 = unlimited
    stackable: bool = False  # if not, only the best non-stackable campaign applies to a bill
    note: str = ""
    created_at: datetime = Field(default_factory=utcnow)


# ------------------------------------------------------- reservations / waitlist

class ReservationKind(str, Enum):
    booking = "booking"
    waitlist = "waitlist"


class ReservationStatus(str, Enum):
    booked = "booked"  # bookings
    waiting = "waiting"  # walk-ins on the waitlist
    notified = "notified"  # told their table is ready
    seated = "seated"
    no_show = "no_show"
    cancelled = "cancelled"


class Reservation(Synced, table=True):
    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id", index=True)
    kind: ReservationKind = ReservationKind.booking
    status: ReservationStatus = ReservationStatus.booked
    name: str
    phone: str = ""
    party_size: int = 2
    at: datetime = Field(default_factory=utcnow, index=True)  # booking time, or arrival for the waitlist
    quoted_minutes: int = 0  # waitlist only
    table_id: int | None = Field(default=None, foreign_key="diningtable.id")
    order_id: int | None = Field(default=None, foreign_key="order.id")
    user_id: int | None = Field(default=None, foreign_key="user.id")
    note: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    notified_at: datetime | None = None
    seated_at: datetime | None = None


class ExpenseCategory(str, Enum):
    rent = "rent"
    utilities = "utilities"  # electricity, water, gas, internet
    salaries = "salaries"  # fixed monthly pay not tracked by the clock
    supplies = "supplies"  # packaging, cleaning, non-recipe items
    marketing = "marketing"
    maintenance = "maintenance"
    fees = "fees"  # card/QR processing, delivery-app commission, bank
    other = "other"


class Expense(SQLModel, table=True):
    """Operating costs outside recipes and the time clock, for the P&L."""

    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id", index=True)
    day: date = Field(index=True)
    category: ExpenseCategory
    amount: int  # minor units
    note: str = ""
    user_id: int | None = Field(default=None, foreign_key="user.id")
    created_at: datetime = Field(default_factory=utcnow)


# ----------------------------------------------------------------------- AI


class AIMessage(SQLModel, table=True):
    """Assistant chat history (plain text turns), per user."""

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    role: str  # "user" | "assistant"
    content: str
    created_at: datetime = Field(default_factory=utcnow)


class AIBriefing(SQLModel, table=True):
    """Cached daily owner briefing, so it is generated (and paid for) once per day and scope."""

    id: int | None = Field(default=None, primary_key=True)
    day: date = Field(index=True)
    scope: str = Field(index=True)  # "all" or a branch id
    content: str
    model: str
    created_at: datetime = Field(default_factory=utcnow)


class AIUsage(SQLModel, table=True):
    """Token usage per call, to show what the AI features cost."""

    id: int | None = Field(default=None, primary_key=True)
    feature: str  # "assistant" | "briefing"
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    created_at: datetime = Field(default_factory=utcnow, index=True)


# ------------------------------------------------------------------ sync bookkeeping

class SyncOutbox(SQLModel, table=True):
    """Node only: rows changed locally and not yet acknowledged by HQ. Written in the same
    transaction as the change itself (transactional outbox), so nothing is lost on a crash."""

    id: int | None = Field(default=None, primary_key=True)
    table_name: str
    row_uuid: str = Field(max_length=32)
    deleted: bool = False
    error: str = ""  # set when HQ rejected the row; it's parked and shown on the sync page
    created_at: datetime = Field(default_factory=utcnow)


class SyncState(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    branch_uuid: str = ""
    master_version: str = ""
    last_push_at: datetime | None = None
    last_pull_at: datetime | None = None
    last_attempt_at: datetime | None = None
    last_error: str = ""

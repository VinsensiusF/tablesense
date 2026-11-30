"""Database tables. Money columns are integers in minor units (see app/money.py)."""
from datetime import datetime, timezone
from enum import Enum

from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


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


class KitchenStatus(str, Enum):
    new = "new"  # on the ticket, not yet sent
    sent = "sent"  # cooking
    ready = "ready"  # ready to serve


class PaymentMethod(str, Enum):
    cash = "cash"
    card = "card"
    qr = "qr"  # QR / e-wallet
    transfer = "transfer"


class Branch(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    address: str = ""
    active: bool = True


class User(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    role: Role
    pin_hash: str
    # None = can work in every branch (typical for the owner)
    branch_id: int | None = Field(default=None, foreign_key="branch.id")
    active: bool = True


class Category(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    sort_order: int = 0


class MenuItem(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    category_id: int = Field(foreign_key="category.id")
    price: int  # minor units
    active: bool = True


class Modifier(SQLModel, table=True):
    """An add-on for a menu item, e.g. 'Extra cheese' (+1.00) or 'No onion' (0)."""

    id: int | None = Field(default=None, primary_key=True)
    menu_item_id: int = Field(foreign_key="menuitem.id")
    name: str
    price_delta: int = 0


class DiningTable(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id")
    name: str
    seats: int = 4


class Shift(SQLModel, table=True):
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


class Order(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    branch_id: int = Field(foreign_key="branch.id")
    table_id: int | None = Field(default=None, foreign_key="diningtable.id")
    user_id: int = Field(foreign_key="user.id")
    order_type: OrderType = OrderType.dine_in
    status: OrderStatus = OrderStatus.open
    guests: int = 1
    note: str = ""
    discount: int = 0
    subtotal: int = 0
    service_charge: int = 0
    tax: int = 0
    total: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    closed_at: datetime | None = None
    void_reason: str = ""


class OrderItem(SQLModel, table=True):
    """A ticket line. Name and price are copied from the menu at order time,
    so later menu edits never rewrite past sales."""

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    menu_item_id: int = Field(foreign_key="menuitem.id")
    name: str
    modifiers: str = ""
    unit_price: int
    qty: int = 1
    note: str = ""
    kitchen_status: KitchenStatus = KitchenStatus.new


class Payment(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    shift_id: int = Field(foreign_key="shift.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    method: PaymentMethod
    amount: int  # applied to the bill
    tendered: int = 0  # cash handed over
    change: int = 0
    created_at: datetime = Field(default_factory=utcnow)

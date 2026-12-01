"""Create the first branch and owner, optionally with demo data.

    python -m app.seed --owner-pin 4821            # production: empty restaurant + owner
    python -m app.seed --owner-pin 1234 --demo     # demo menu, tables and staff
"""
import argparse
import random
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from sqlmodel import Session, select

from .db import engine, init_db
from .models import (
    AuditEvent,
    Branch,
    BreakEntry,
    Campaign,
    Category,
    DiningTable,
    Expense,
    ExpenseCategory,
    Ingredient,
    MenuItem,
    Modifier,
    MovementReason,
    OrderType,
    PaymentMethod,
    POStatus,
    RecipeLine,
    Reservation,
    ReservationKind,
    ReservationStatus,
    RewardKind,
    Role,
    ScheduledShift,
    Shift,
    StockMovement,
    Supplier,
    TimeEntry,
    User,
)
from .security import hash_pin
from .timeutil import local_to_utc, today

DEMO_MENU = {
    "Mains": [("Nasi Goreng Spesial", 45000), ("Mie Goreng Jawa", 40000), ("Ayam Bakar Madu", 55000),
              ("Sate Ayam (10)", 50000)],
    "Starters": [("Lumpia Sayur", 25000), ("Tahu Crispy", 20000)],
    "Drinks": [("Es Teh Manis", 10000), ("Es Jeruk", 15000), ("Kopi Susu", 22000), ("Air Mineral", 8000)],
    "Desserts": [("Es Campur", 25000), ("Pisang Goreng Keju", 22000)],
}
DEMO_MODIFIERS = {
    "Nasi Goreng Spesial": [("Extra telur", 5000), ("Pedas", 0), ("Tidak pedas", 0)],
    "Kopi Susu": [("Less sugar", 0), ("Extra shot", 8000)],
}

# name: (unit, cost per unit, opening stock, reorder at, par)
DEMO_INGREDIENTS = {
    "Rice": ("kg", 14000, 20, 5, 25),
    "Egg": ("pcs", 2000, 60, 30, 120),
    "Chicken": ("kg", 38000, 8, 3, 12),
    "Noodles": ("kg", 22000, 2, 3, 10),
    "Cooking oil": ("l", 18000, 10, 3, 12),
    "Coffee beans": ("kg", 180000, 1.5, 1, 3),
    "Milk": ("l", 19000, 6, 4, 12),
    "Tea": ("kg", 60000, 1, 0.3, 1.5),
    "Sugar": ("kg", 16000, 5, 2, 8),
}
# dish: [(ingredient, qty per portion)]
DEMO_RECIPES = {
    "Nasi Goreng Spesial": [("Rice", "0.2"), ("Egg", "1"), ("Chicken", "0.05"), ("Cooking oil", "0.02")],
    "Mie Goreng Jawa": [("Noodles", "0.15"), ("Egg", "1"), ("Chicken", "0.04"), ("Cooking oil", "0.02")],
    "Ayam Bakar Madu": [("Chicken", "0.25"), ("Rice", "0.15"), ("Sugar", "0.01")],
    "Sate Ayam (10)": [("Chicken", "0.2"), ("Cooking oil", "0.01")],
    "Es Teh Manis": [("Tea", "0.005"), ("Sugar", "0.02")],
    "Kopi Susu": [("Coffee beans", "0.018"), ("Milk", "0.15"), ("Sugar", "0.015")],
}
DEMO_MODIFIER_RECIPES = {("Nasi Goreng Spesial", "Extra telur"): [("Egg", "1")],
                         ("Kopi Susu", "Extra shot"): [("Coffee beans", "0.009")]}


def seed_inventory(session: Session, branch: Branch) -> None:
    supplier = Supplier(name="Pasar Induk Supplier", phone="+62 812 0000 0000", note="Delivers Mon/Thu")
    session.add(supplier)
    session.flush()
    ings: dict[str, Ingredient] = {}
    for name, (unit, cost, opening, reorder, par) in DEMO_INGREDIENTS.items():
        ing = Ingredient(name=name, unit=unit, unit_cost=Decimal(cost), reorder_level=Decimal(str(reorder)),
                         par_level=Decimal(str(par)), supplier_id=supplier.id)
        session.add(ing)
        session.flush()
        ings[name] = ing
        session.add(StockMovement(branch_id=branch.id, ingredient_id=ing.id, change=Decimal(str(opening)),
                                  reason=MovementReason.opening, unit_cost=ing.unit_cost))
    items = {i.name: i for i in session.exec(select(MenuItem))}
    for dish, lines in DEMO_RECIPES.items():
        for ing_name, q in lines:
            session.add(RecipeLine(menu_item_id=items[dish].id, ingredient_id=ings[ing_name].id, quantity=Decimal(q)))
    for (dish, mod_name), lines in DEMO_MODIFIER_RECIPES.items():
        mod = session.exec(select(Modifier).where(Modifier.menu_item_id == items[dish].id,
                                                  Modifier.name == mod_name)).one()
        for ing_name, q in lines:
            session.add(RecipeLine(modifier_id=mod.id, ingredient_id=ings[ing_name].id, quantity=Decimal(q)))


def seed_attendance(session: Session, branch: Branch) -> None:
    """Rates, a two-week roster and last week's punches (one late, one absence) for the demo report."""
    rates = {"Rina": 35000, "Budi": 20000, "Kitchen": 22000}
    staff = [u for u in session.exec(select(User)) if u.name.split(" ")[0] in rates]
    for u in staff:
        u.hourly_rate = rates[u.name.split(" ")[0]]
        session.add(u)
    d0 = today()
    for u in staff:
        for offset in range(-6, 8):
            day = d0 + timedelta(days=offset)
            if day.weekday() == 0:  # Monday off
                continue
            session.add(ScheduledShift(user_id=u.id, branch_id=branch.id, day=day, start=time(10), end=time(18)))
            if offset >= 0:
                continue
            if u.name.startswith("Budi") and offset == -3:
                continue  # absent
            late = 17 if (u.name.startswith("Kitchen") and offset == -2) else 0
            start = local_to_utc(day, time(9, 55)) + timedelta(minutes=late)
            entry = TimeEntry(user_id=u.id, branch_id=branch.id, clock_in=start,
                              clock_out=local_to_utc(day, time(18, 5)))
            session.add(entry)
            session.flush()
            session.add(BreakEntry(time_entry_id=entry.id, start=local_to_utc(day, time(14)),
                                   end=local_to_utc(day, time(14, 30))))


def seed_sales_history(session: Session, days: int) -> None:
    """Realistic-looking past sales for the dashboard: lunch and dinner peaks, busier weekends,
    a second branch, and monthly expenses. Uses the real order services so totals, payments
    and stock deductions are consistent."""
    from .services import orders as svc

    rng = random.Random(42)
    main = session.exec(select(Branch).order_by(Branch.id)).first()
    second = Branch(name="Kemang", address="Jl. Kemang Raya")
    session.add(second)
    session.flush()
    for n in range(1, 7):
        session.add(DiningTable(branch_id=second.id, name=f"K{n}"))
    owner = session.exec(select(User).where(User.role == Role.owner)).first()
    cashier2 = User(name="Sari (Cashier Kemang)", role=Role.cashier, pin_hash=hash_pin("4444"), branch_id=second.id,
                    hourly_rate=20000)
    cook2 = User(name="Dewi (Cook Kemang)", role=Role.kitchen, pin_hash=hash_pin("5555"), branch_id=second.id,
                 hourly_rate=22000)
    session.add_all([cashier2, cook2])
    session.commit()

    # Time clock history so labor cost % is realistic. The main branch's last 6 days already exist.
    crews = {main.id: [u for u in session.exec(select(User).where(User.branch_id == main.id))],
             second.id: [cashier2, cook2]}
    for bid, crew in crews.items():
        for back in range(days, 0 if bid == second.id else 6, -1):
            day = today() - timedelta(days=back)
            for i, u in enumerate(crew):
                start = time(10) if i % 2 == 0 else time(13)
                end = time(19) if i % 2 == 0 else time(22)
                e = TimeEntry(user_id=u.id, branch_id=bid,
                              clock_in=local_to_utc(day, start) + timedelta(minutes=rng.randint(-8, 12)),
                              clock_out=local_to_utc(day, end) + timedelta(minutes=rng.randint(0, 10)))
                session.add(e)
                session.flush()
                session.add(BreakEntry(time_entry_id=e.id, start=local_to_utc(day, time(15)),
                                       end=local_to_utc(day, time(15, 45))))
    session.commit()

    items = list(session.exec(select(MenuItem)))
    weights = [5 if "Nasi" in i.name or "Es Teh" in i.name else 3 if i.category_id <= 3 else 1 for i in items]
    hours = [11, 12, 12, 13, 13, 14, 15, 17, 18, 18, 19, 19, 19, 20, 20, 21]
    d0 = today()
    from .services import shifts as shift_svc

    budi = session.exec(select(User).where(User.name.startswith("Budi"))).first() or owner
    rina = session.exec(select(User).where(User.name.startswith("Rina"))).first() or owner
    # Demo story for the loss-prevention report: Sari (Kemang) takes sent items off bills,
    # discounts more and runs short on cash; Budi is a normal cashier.
    habits = {main.id: (budi, rina, 0.01, 0.05, 0), second.id: (cashier2, owner, 0.07, 0.14, 1)}
    # A promo code that both cashiers can type in. Sari types it on far more bills than guests
    # plausibly bring it, which the campaigns table on the loss report points out.
    welcome = Campaign(name="Welcome 10%", code="WELCOME10", reward=RewardKind.percent_off, value=10,
                       min_spend=50000, max_discount=25000, note="Instagram launch promo")
    session.add(welcome)
    session.commit()
    code_rate = {main.id: 0.03, second.id: 0.16}
    from .services import campaigns as camp_svc
    for branch, scale in ((main, 1.0), (second, 0.6)):
        cashier, approver, removal_rate, discount_rate, short = habits[branch.id]
        tables = list(session.exec(select(DiningTable).where(DiningTable.branch_id == branch.id)))
        for back in range(days, 0, -1):
            day = d0 - timedelta(days=back)
            weekend = day.weekday() >= 4
            n_orders = int(rng.randint(22, 34) * scale * (1.35 if weekend else 1.0))
            shift = Shift(branch_id=branch.id, opened_by=cashier.id, opening_float=500000,
                          opened_at=local_to_utc(day, time(10)))
            session.add(shift)
            session.commit()
            for _ in range(n_orders):
                kind = OrderType.dine_in if rng.random() < 0.65 else OrderType.takeaway
                order = svc.create_order(session, cashier, branch.id, kind, rng.choice(tables).id if kind ==
                                         OrderType.dine_in else None, guests=rng.randint(1, 4))
                if order.total:  # table already has an open bill from this loop: skip
                    continue
                for item in rng.choices(items, weights=weights, k=rng.randint(1, 4)):
                    svc.add_item(session, order, item)
                if rng.random() < removal_rate:
                    extra = svc.add_item(session, order, rng.choice(items[:6]))
                    svc.send_to_kitchen(session, order)
                    svc.change_qty(session, order, extra.id, -1, cashier)
                if rng.random() < discount_rate:
                    svc.set_discount(session, order, order.subtotal // 10 // 1000 * 1000, approver)
                elif rng.random() < code_rate[branch.id] and order.subtotal >= welcome.min_spend:
                    camp_svc.apply_code(session, order, "WELCOME10", cashier)
                at = local_to_utc(day, time(rng.choice(hours), rng.randint(0, 59)))
                if rng.random() < 0.012:
                    svc.void_order(session, order, rng.choice(["customer left", "wrong table", "duplicate"]), approver)
                    order.created_at, order.closed_at = at - timedelta(minutes=20), at
                    session.add(order)
                else:
                    method = rng.choices([PaymentMethod.cash, PaymentMethod.qr, PaymentMethod.card], [4, 4, 2])[0]
                    payment = svc.take_payment(session, order, shift, cashier, method, order.total)
                    order.created_at, order.closed_at, payment.created_at = at - timedelta(minutes=40), at, at
                    session.add_all([order, payment])
                    for m in session.exec(select(StockMovement).where(StockMovement.order_id == order.id)):
                        m.created_at = at
                        session.add(m)
                for e in session.exec(select(AuditEvent).where(AuditEvent.order_id == order.id)):
                    e.created_at = at - timedelta(minutes=10)
                    session.add(e)
            session.commit()
            expected = shift_svc.expected_cash(session, shift)
            gap = -rng.randint(3, 9) * 10000 if short and rng.random() < 0.35 else rng.choice([0, 0, 0, -2000, 1000])
            shift_svc.close_shift(session, shift, approver, expected + gap)
            shift.closed_at = local_to_utc(day, time(22))
            session.add(shift)
            for e in session.exec(select(AuditEvent).where(AuditEvent.shift_id == shift.id)):
                e.created_at = shift.closed_at
                session.add(e)
            session.commit()
        # Weekly stock counts. Kemang's chicken keeps coming up short.
        for back in range(days, 0, -7):
            w_start, w_end = d0 - timedelta(days=back), d0 - timedelta(days=max(back - 7, 0))
            lo, hi = local_to_utc(w_start, time(0)), local_to_utc(w_end, time(0))
            used: dict[int, Decimal] = {}
            for m in session.exec(select(StockMovement).where(
                    StockMovement.branch_id == branch.id, StockMovement.reason == MovementReason.sale,
                    StockMovement.created_at >= lo, StockMovement.created_at < hi)):
                used[m.ingredient_id] = used.get(m.ingredient_id, Decimal(0)) - Decimal(m.change)
            for iid, qty in used.items():
                ing = session.get(Ingredient, iid)
                pct = Decimal("0.09") if branch is second and ing.name == "Chicken" else \
                    Decimal(rng.choice(["0", "0.005", "0.01", "0.015", "0.02"]))
                if qty and pct:
                    session.add(StockMovement(branch_id=branch.id, ingredient_id=iid, change=-(qty * pct).quantize(
                        Decimal("0.001")), reason=MovementReason.count, unit_cost=ing.unit_cost, user_id=approver.id,
                        created_at=hi - timedelta(hours=2)))
        session.commit()
        for back in range(0, days, 30):
            day = (d0 - timedelta(days=back)).replace(day=1)
            for cat, amount in ((ExpenseCategory.rent, 15000000), (ExpenseCategory.utilities, 3500000),
                                (ExpenseCategory.fees, 1200000)):
                session.add(Expense(branch_id=branch.id, day=day, category=cat, amount=int(amount * scale),
                                    user_id=owner.id, note="demo"))
    # top stock back up so the demo doesn't start deep in the negative
    for ing in session.exec(select(Ingredient)):
        for branch in (main, second):
            level = sum(m.change for m in session.exec(select(StockMovement).where(
                StockMovement.branch_id == branch.id, StockMovement.ingredient_id == ing.id)))
            target = Decimal(ing.par_level)
            if level < target:
                session.add(StockMovement(branch_id=branch.id, ingredient_id=ing.id, change=target - level,
                                          reason=MovementReason.purchase, unit_cost=ing.unit_cost,
                                          created_at=datetime.now(timezone.utc) - timedelta(days=1), note="demo restock"))
    session.commit()
    # A chicken price spike, so the Margins page has something to say.
    from .services import inventory as inv

    supplier = session.exec(select(Supplier)).first()
    chicken = session.exec(select(Ingredient).where(Ingredient.name == "Chicken")).first()
    if supplier and chicken:
        po = inv.create_po(session, main.id, supplier.id, owner, note="demo: chicken price spike")
        inv.add_po_line(session, po, chicken.id, Decimal(5), 350000)  # 70.000 / kg
        inv.set_po_status(session, po, POStatus.received, owner)


def seed_campaigns_and_bookings(session: Session) -> None:
    """Running promotions and today's bookings, so those screens aren't empty in the demo."""
    cats = {c.name: c.id for c in session.exec(select(Category))}
    item = {m.name: m.id for m in session.exec(select(MenuItem))}
    session.add_all([
        Campaign(name="Morning coffee", reward=RewardKind.fixed_price, value=15000, start_time=time(7),
                 end_time=time(10, 30), item_ids=str(item["Kopi Susu"]), stackable=True),
        Campaign(name="Happy hour", reward=RewardKind.percent_off, value=20, days="01234", start_time=time(15),
                 end_time=time(18), category_ids=str(cats["Drinks"]), note="Fill the quiet afternoon"),
        Campaign(name="Es Teh buy 1 get 1", reward=RewardKind.buy_x_get_y, buy_qty=1, get_qty=1, value=100,
                 days="56", item_ids=str(item["Es Teh Manis"]), stackable=True),
        Campaign(name="Lunch combo", reward=RewardKind.bundle, buy_qty=2, value=55000, days="01234",
                 start_time=time(11), end_time=time(14), item_ids=f"{item['Nasi Goreng Spesial']},{item['Kopi Susu']}"),
        Campaign(name="Takeaway Rp 5.000 off", reward=RewardKind.amount_off, value=5000, order_types="takeaway",
                 min_spend=40000, active=False),
    ])
    main = session.exec(select(Branch).order_by(Branch.id)).first()
    tables = {t.name: t.id for t in session.exec(select(DiningTable).where(DiningTable.branch_id == main.id))}
    d0 = today()
    now = datetime.now(timezone.utc)
    session.add_all([
        Reservation(branch_id=main.id, name="Andi Wijaya", phone="0812 3456 7890", party_size=4,
                    at=local_to_utc(d0, time(19)), table_id=tables.get("T2"), note="Birthday, cake at 20:00"),
        Reservation(branch_id=main.id, name="Maria Santoso", phone="0813 2222 1111", party_size=6,
                    at=local_to_utc(d0, time(19, 30)), table_id=tables.get("T7")),
        Reservation(branch_id=main.id, name="Kevin Tan", phone="+65 9123 4567", party_size=2,
                    at=local_to_utc(d0, time(20, 15)), note="Window seat if possible"),
        Reservation(branch_id=main.id, name="Rizky", phone="0857 1111 2222", party_size=3,
                    at=local_to_utc(d0 + timedelta(days=1), time(12, 30)), table_id=tables.get("T3")),
        Reservation(branch_id=main.id, kind=ReservationKind.waitlist, status=ReservationStatus.waiting, name="Dina",
                    phone="0811 9999 8888", party_size=2, quoted_minutes=15, at=now - timedelta(minutes=12)),
        Reservation(branch_id=main.id, kind=ReservationKind.waitlist, status=ReservationStatus.waiting, name="Pak Hendra",
                    phone="0812 7777 6666", party_size=5, quoted_minutes=25, at=now - timedelta(minutes=4)),
    ])
    session.commit()


def seed(session: Session, owner_pin: str, demo: bool, history_days: int = 0) -> None:
    if session.exec(select(User)).first():
        print("Database already has users; nothing to do.")
        return
    branch = Branch(name="Main Branch")
    session.add(branch)
    session.flush()
    session.add(User(name="Owner", role=Role.owner, pin_hash=hash_pin(owner_pin)))
    if demo:
        session.add(User(name="Rina (Manager)", role=Role.manager, pin_hash=hash_pin("2222"), branch_id=branch.id))
        session.add(User(name="Budi (Cashier)", role=Role.cashier, pin_hash=hash_pin("1111"), branch_id=branch.id))
        session.add(User(name="Kitchen", role=Role.kitchen, pin_hash=hash_pin("3333"), branch_id=branch.id))
        for n in range(1, 9):
            session.add(DiningTable(branch_id=branch.id, name=f"T{n}", seats=4 if n < 7 else 6))
        for order, (cat_name, dishes) in enumerate(DEMO_MENU.items()):
            cat = Category(name=cat_name, sort_order=order)
            session.add(cat)
            session.flush()
            for name, price in dishes:
                item = MenuItem(name=name, category_id=cat.id, price=price)
                session.add(item)
                session.flush()
                for mod_name, delta in DEMO_MODIFIERS.get(name, []):
                    session.add(Modifier(menu_item_id=item.id, name=mod_name, price_delta=delta))
        session.flush()
        seed_inventory(session, branch)
        seed_attendance(session, branch)
    session.commit()
    if demo and history_days:
        print(f"Generating {history_days} days of demo sales for 2 branches (takes about a minute)...")
        seed_sales_history(session, history_days)
        seed_campaigns_and_bookings(session)
    pins = " Demo PINs: manager 2222, cashier 1111, kitchen 3333" + (", Kemang cashier 4444." if history_days else ".")
    print("Seeded. Log in as Owner with your PIN." + (pins if demo else ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner-pin", required=True)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--history-days", type=int, default=60, help="days of fake sales with --demo (0 = none)")
    args = parser.parse_args()
    if not (args.owner_pin.isdigit() and 4 <= len(args.owner_pin) <= 8):
        parser.error("PIN must be 4 to 8 digits")
    init_db()
    with Session(engine) as session:
        seed(session, args.owner_pin, args.demo, args.history_days if args.demo else 0)


if __name__ == "__main__":
    main()

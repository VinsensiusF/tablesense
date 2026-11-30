"""Create the first branch and owner, optionally with demo data.

    python -m app.seed --owner-pin 4821            # production: empty restaurant + owner
    python -m app.seed --owner-pin 1234 --demo     # demo menu, tables and staff
"""
import argparse

from sqlmodel import Session, select

from .db import engine, init_db
from datetime import time, timedelta
from decimal import Decimal

from .models import (
    Branch, Category, DiningTable, Ingredient, MenuItem, Modifier, MovementReason, RecipeLine, Role, StockMovement,
    ScheduledShift, Supplier, TimeEntry, BreakEntry, User,
)
from .timeutil import local_to_utc, today
from .security import hash_pin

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


def seed(session: Session, owner_pin: str, demo: bool) -> None:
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
    print("Seeded. Log in as Owner with your PIN." + (" Demo PINs: manager 2222, cashier 1111, kitchen 3333." if demo else ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner-pin", required=True)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    if not (args.owner_pin.isdigit() and 4 <= len(args.owner_pin) <= 8):
        parser.error("PIN must be 4 to 8 digits")
    init_db()
    with Session(engine) as session:
        seed(session, args.owner_pin, args.demo)


if __name__ == "__main__":
    main()

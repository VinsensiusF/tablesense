"""Create the first branch and owner, optionally with demo data.

    python -m app.seed --owner-pin 4821            # production: empty restaurant + owner
    python -m app.seed --owner-pin 1234 --demo     # demo menu, tables and staff
"""
import argparse

from sqlmodel import Session, select

from .db import engine, init_db
from .models import Branch, Category, DiningTable, MenuItem, Modifier, Role, User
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

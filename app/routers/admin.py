"""Back-office setup: menu, tables, staff. Managers and owners only."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..db import get_session
from ..deps import MANAGERS, active_branch, require_roles
from ..models import Branch, Category, DiningTable, MenuItem, Modifier, Role, User
from ..money import MoneyError, to_minor
from ..security import hash_pin
from ..web import flash, templates

router = APIRouter(prefix="/admin")
managers = require_roles(*MANAGERS)


def back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


@router.get("/menu")
def menu(request: Request, user: User = Depends(managers), session: Session = Depends(get_session)):
    categories = session.exec(select(Category).order_by(Category.sort_order, Category.name)).all()
    items = session.exec(select(MenuItem).order_by(MenuItem.name)).all()
    mods: dict[int, list[Modifier]] = {}
    for m in session.exec(select(Modifier)):
        mods.setdefault(m.menu_item_id, []).append(m)
    return templates.TemplateResponse(request, "admin/menu.html",
                                      {"user": user, "categories": categories, "items": items, "mods": mods})


@router.post("/categories")
def add_category(request: Request, name: str = Form(...), sort_order: int = Form(0),
                 user: User = Depends(managers), session: Session = Depends(get_session)):
    if name.strip():
        session.add(Category(name=name.strip(), sort_order=sort_order))
        session.commit()
    return back("/admin/menu")


@router.post("/items")
def add_item(request: Request, name: str = Form(...), category_id: int = Form(...), price: str = Form(...),
             user: User = Depends(managers), session: Session = Depends(get_session)):
    try:
        if not session.get(Category, category_id):
            raise MoneyError("Pick a category")
        session.add(MenuItem(name=name.strip(), category_id=category_id, price=to_minor(price)))
        session.commit()
    except MoneyError as exc:
        flash(request, str(exc), "error")
    return back("/admin/menu")


@router.post("/items/{item_id}")
def update_item(request: Request, item_id: int, price: str = Form(...), active: bool = Form(False),
                user: User = Depends(managers), session: Session = Depends(get_session)):
    item = session.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404)
    try:
        item.price = to_minor(price)
        item.active = active
        session.add(item)
        session.commit()
    except MoneyError as exc:
        flash(request, str(exc), "error")
    return back("/admin/menu")


@router.post("/items/{item_id}/modifiers")
def add_modifier(request: Request, item_id: int, name: str = Form(...), price_delta: str = Form("0"),
                 user: User = Depends(managers), session: Session = Depends(get_session)):
    if not session.get(MenuItem, item_id):
        raise HTTPException(status_code=404)
    try:
        session.add(Modifier(menu_item_id=item_id, name=name.strip(), price_delta=to_minor(price_delta or "0")))
        session.commit()
    except MoneyError as exc:
        flash(request, str(exc), "error")
    return back("/admin/menu")


@router.get("/tables")
def tables(request: Request, user: User = Depends(managers), branch: Branch = Depends(active_branch),
           session: Session = Depends(get_session)):
    rows = session.exec(select(DiningTable).where(DiningTable.branch_id == branch.id).order_by(DiningTable.id)).all()
    return templates.TemplateResponse(request, "admin/tables.html", {"user": user, "branch": branch, "tables": rows})


def _public_base(request: Request) -> str:
    from ..config import settings

    return (settings.public_url or str(request.base_url)).rstrip("/")


@router.get("/tables/qr")
def table_qr(request: Request, user: User = Depends(managers), branch: Branch = Depends(active_branch),
             session: Session = Depends(get_session)):
    import segno

    base = _public_base(request)
    cards = []
    for t in session.exec(select(DiningTable).where(DiningTable.branch_id == branch.id).order_by(DiningTable.id)):
        if not t.qr_token:
            continue
        url = f"{base}/t/{t.qr_token}"
        cards.append({"table": t, "url": url, "svg": segno.make(url, error="m").svg_inline(scale=5, border=2)})
    return templates.TemplateResponse(request, "admin/table_qr.html", {"user": user, "branch": branch, "cards": cards})


@router.post("/tables/{table_id}/new-qr")
def new_qr(request: Request, table_id: int, user: User = Depends(managers), session: Session = Depends(get_session)):
    from ..models import new_qr_token

    t = session.get(DiningTable, table_id)
    if not t:
        raise HTTPException(status_code=404)
    t.qr_token = new_qr_token()
    session.add(t)
    session.commit()
    flash(request, f"New QR code for {t.name}. Print it again; the old one no longer works.", "success")
    return back("/admin/tables")


@router.post("/tables")
def add_table(request: Request, name: str = Form(...), seats: int = Form(4), user: User = Depends(managers),
              branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    if name.strip():
        session.add(DiningTable(branch_id=branch.id, name=name.strip(), seats=seats))
        session.commit()
    return back("/admin/tables")


@router.get("/staff")
def staff(request: Request, user: User = Depends(managers), session: Session = Depends(get_session)):
    users = session.exec(select(User).order_by(User.name)).all()
    branches = session.exec(select(Branch).order_by(Branch.id)).all()
    return templates.TemplateResponse(request, "admin/staff.html",
                                      {"user": user, "users": users, "branches": branches,
                                       "branch_names": {b.id: b.name for b in branches},
                                       "roles": [r for r in Role if user.role == Role.owner or r != Role.owner]})


@router.post("/staff")
def add_staff(request: Request, name: str = Form(...), role: Role = Form(...), pin: str = Form(...),
              branch_id: int | None = Form(None), hourly_rate: str = Form(""), user: User = Depends(managers),
              session: Session = Depends(get_session)):
    if role == Role.owner and user.role != Role.owner:
        raise HTTPException(status_code=403, detail="Only the owner can add owners")
    if not (pin.isdigit() and 4 <= len(pin) <= 8):
        flash(request, "PIN must be 4 to 8 digits", "error")
        return back("/admin/staff")
    try:
        rate = to_minor(hourly_rate) if hourly_rate.strip() else 0
    except MoneyError as exc:
        flash(request, str(exc), "error")
        return back("/admin/staff")
    session.add(User(name=name.strip(), role=role, pin_hash=hash_pin(pin), branch_id=branch_id, hourly_rate=rate))
    session.commit()
    flash(request, f"{name} added", "success")
    return back("/admin/staff")


@router.post("/staff/{user_id}/rate")
def set_rate(request: Request, user_id: int, hourly_rate: str = Form(...), user: User = Depends(managers),
             session: Session = Depends(get_session)):
    target = session.get(User, user_id)
    if not target or (target.role == Role.owner and user.role != Role.owner):
        raise HTTPException(status_code=403)
    try:
        target.hourly_rate = to_minor(hourly_rate or "0")
        session.add(target)
        session.commit()
    except MoneyError as exc:
        flash(request, str(exc), "error")
    return back("/admin/staff")


@router.post("/staff/{user_id}/toggle")
def toggle_staff(request: Request, user_id: int, user: User = Depends(managers),
                 session: Session = Depends(get_session)):
    target = session.get(User, user_id)
    if not target or target.id == user.id or (target.role == Role.owner and user.role != Role.owner):
        raise HTTPException(status_code=403)
    target.active = not target.active
    session.add(target)
    session.commit()
    return back("/admin/staff")


@router.post("/branches")
def add_branch(request: Request, name: str = Form(...), address: str = Form(""),
               user: User = Depends(require_roles(Role.owner)), session: Session = Depends(get_session)):
    session.add(Branch(name=name.strip(), address=address.strip()))
    session.commit()
    return back("/admin/staff")

"""Back-office setup: menu, tables, staff. Managers and owners only."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..db import get_session
from ..deps import MANAGERS, active_branch, require_roles
from ..models import Branch, Campaign, Category, DiningTable, MenuItem, Modifier, RewardKind, Role, User
from ..money import MoneyError, to_minor
from ..security import hash_pin
from ..web import flash, templates

router = APIRouter(prefix="/admin")
managers = require_roles(*MANAGERS)


def back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def price_of(text: str) -> int:
    value = to_minor(text)
    if value < 0:
        raise MoneyError("Price can't be negative")
    return value


def _can_manage(user: User, target: User) -> bool:
    """Owners manage everyone. A manager tied to a branch manages only that branch's staff,
    never owners, and never their own account (no raising your own rate)."""
    if user.role == Role.owner:
        return True
    if target.role == Role.owner or target.id == user.id:
        return False
    return user.branch_id is None or target.branch_id == user.branch_id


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
        if not name.strip():
            raise MoneyError("Give the dish a name")
        session.add(MenuItem(name=name.strip(), category_id=category_id, price=price_of(price)))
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
        item.price = price_of(price)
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
def new_qr(request: Request, table_id: int, user: User = Depends(managers), branch: Branch = Depends(active_branch),
           session: Session = Depends(get_session)):
    from ..models import new_qr_token

    t = session.get(DiningTable, table_id)
    if not t or t.branch_id != branch.id:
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
        session.add(DiningTable(branch_id=branch.id, name=name.strip(), seats=max(1, min(seats, 100))))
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
    if user.role != Role.owner and user.branch_id is not None:
        branch_id = user.branch_id  # a branch manager hires for their own branch only
    if branch_id is not None and not session.get(Branch, branch_id):
        flash(request, "Branch not found", "error")
        return back("/admin/staff")
    if not name.strip():
        flash(request, "A name is required", "error")
        return back("/admin/staff")
    if not (pin.isdigit() and 4 <= len(pin) <= 8):
        flash(request, "PIN must be 4 to 8 digits", "error")
        return back("/admin/staff")
    try:
        rate = price_of(hourly_rate) if hourly_rate.strip() else 0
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
    if not target or not _can_manage(user, target):
        raise HTTPException(status_code=403)
    try:
        target.hourly_rate = price_of(hourly_rate or "0")
        session.add(target)
        session.commit()
    except MoneyError as exc:
        flash(request, str(exc), "error")
    return back("/admin/staff")


@router.post("/staff/{user_id}/toggle")
def toggle_staff(request: Request, user_id: int, user: User = Depends(managers),
                 session: Session = Depends(get_session)):
    target = session.get(User, user_id)
    if not target or target.id == user.id or not _can_manage(user, target):
        raise HTTPException(status_code=403)
    target.active = not target.active
    session.add(target)
    session.commit()
    return back("/admin/staff")


@router.post("/branches")
def add_branch(request: Request, name: str = Form(...), address: str = Form(""),
               user: User = Depends(require_roles(Role.owner)), session: Session = Depends(get_session)):
    if not name.strip():
        flash(request, "A branch name is required", "error")
        return back("/admin/staff")
    session.add(Branch(name=name.strip(), address=address.strip()))
    session.commit()
    return back("/admin/staff")


# ------------------------------------------------------------------ campaigns

MONEY_REWARDS = {"amount_off", "fixed_price", "bundle"}


@router.get("/campaigns")
def campaigns_page(request: Request, edit: int | None = None, preset: str = "", user: User = Depends(managers),
                   session: Session = Depends(get_session)):
    from ..services import campaigns as camp

    rows = session.exec(select(Campaign).order_by(Campaign.active.desc(), Campaign.created_at.desc())).all()
    editing = session.get(Campaign, edit) if edit else None
    if editing is None:
        editing = Campaign(**{k: v for k, v in camp.PRESETS.get(preset, {}).items()
                              if k not in ("start_time", "end_time")}) if preset in camp.PRESETS else None
        if editing is not None:
            p = camp.PRESETS[preset]
            editing.start_time = camp.parse_time(p.get("start_time", ""))
            editing.end_time = camp.parse_time(p.get("end_time", ""))
    return templates.TemplateResponse(request, "admin/campaigns.html", {
        "user": user, "rows": rows, "describe": {c.id: camp.describe(session, c) for c in rows},
        "uses": {c.id: camp.uses(session, c) for c in rows}, "editing": editing, "presets": camp.PRESETS,
        "categories": session.exec(select(Category).order_by(Category.sort_order, Category.name)).all(),
        "items": session.exec(select(MenuItem).where(MenuItem.active).order_by(MenuItem.name)).all(),
        "branches": session.exec(select(Branch).where(Branch.active)).all(),
        "ids": camp.ids, "names": camp.names, "money_rewards": MONEY_REWARDS, "rewards": list(RewardKind),
    })


@router.post("/campaigns")
async def save_campaign(request: Request, user: User = Depends(managers), session: Session = Depends(get_session)):
    from ..services import campaigns as camp
    from ..services.errors import POSError

    form = await request.form()
    cid = str(form.get("id", "")).strip()
    c = session.get(Campaign, int(cid)) if cid.isdigit() else Campaign(name="")
    if c is None:
        raise HTTPException(status_code=404)

    def money(key: str) -> int:
        raw = str(form.get(key, "")).strip()
        return to_minor(raw) if raw else 0

    def number(key: str) -> int:
        raw = str(form.get(key, "")).strip()
        return int(raw) if raw else 0

    try:
        c.name = str(form.get("name", "")).strip()
        c.reward = RewardKind(str(form.get("reward", "percent_off")))
        c.value = money("value") if c.reward.value in MONEY_REWARDS else number("value")
        c.buy_qty, c.get_qty = number("buy_qty"), number("get_qty")
        c.max_discount, c.min_spend, c.max_uses = money("max_discount"), money("min_spend"), number("max_uses")
        c.code = camp.normalize_code(str(form.get("code", "")))
        c.stackable = form.get("stackable") == "on"
        c.active = "on" in form.getlist("active")
        text = lambda key: str(form.get(key, ""))  # noqa: E731
        c.starts_on, c.ends_on = camp.parse_date(text("starts_on")), camp.parse_date(text("ends_on"))
        c.start_time, c.end_time = camp.parse_time(text("start_time")), camp.parse_time(text("end_time"))
        c.days = "".join(sorted(d for d in form.getlist("days") if d in "0123456" and len(d) == 1))
        c.branch_ids = ",".join(v for v in form.getlist("branch_ids") if v.isdigit())
        c.order_types = ",".join(v for v in form.getlist("order_types") if v in ("dine_in", "takeaway", "delivery"))
        c.category_ids = ",".join(v for v in form.getlist("category_ids") if v.isdigit())
        c.item_ids = ",".join(v for v in form.getlist("item_ids") if v.isdigit())
        c.note = str(form.get("note", "")).strip()
        camp.validate(c)
        if c.code:
            clash = session.exec(select(Campaign).where(Campaign.code == c.code)).first()
            if clash and clash.id != c.id:
                raise POSError(f"Code {c.code} is already used by “{clash.name}”")
    except (POSError, MoneyError, ValueError) as exc:
        session.rollback()
        flash(request, str(exc), "error")
        return back(f"/admin/campaigns?edit={c.id}" if c.id else "/admin/campaigns")
    session.add(c)
    session.commit()
    flash(request, f"Saved “{c.name}”.", "success")
    return back("/admin/campaigns")


@router.post("/campaigns/{campaign_id}/toggle")
def toggle_campaign(campaign_id: int, user: User = Depends(managers), session: Session = Depends(get_session)):
    c = session.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(status_code=404)
    c.active = not c.active
    session.add(c)
    session.commit()
    return back("/admin/campaigns")

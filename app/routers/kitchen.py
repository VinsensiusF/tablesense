from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, select

from ..db import get_session
from ..deps import active_branch, require_roles
from ..models import Branch, DiningTable, KitchenStatus, Order, OrderItem, OrderStatus, Role, User
from ..web import templates

router = APIRouter(prefix="/kitchen")
cooks = require_roles(Role.owner, Role.manager, Role.cashier, Role.kitchen)


def _tickets(session: Session, branch: Branch):
    rows = session.exec(
        select(OrderItem, Order)
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.branch_id == branch.id, Order.status == OrderStatus.open,
               OrderItem.kitchen_status == KitchenStatus.sent)
        .order_by(Order.id, OrderItem.id)
    ).all()
    tables = {t.id: t.name for t in session.exec(select(DiningTable).where(DiningTable.branch_id == branch.id))}
    tickets: dict[int, dict] = {}
    for line, order in rows:
        t = tickets.setdefault(order.id, {"order": order, "table": tables.get(order.table_id), "lines": []})
        t["lines"].append(line)
    return list(tickets.values())


@router.get("")
def board(request: Request, user: User = Depends(cooks), branch: Branch = Depends(active_branch),
          session: Session = Depends(get_session)):
    template = "partials/kitchen_tickets.html" if request.headers.get("HX-Request") else "kitchen.html"
    return templates.TemplateResponse(request, template, {"user": user, "branch": branch,
                                                          "tickets": _tickets(session, branch)})


@router.post("/lines/{line_id}/ready")
def ready(request: Request, line_id: int, user: User = Depends(cooks), branch: Branch = Depends(active_branch),
          session: Session = Depends(get_session)):
    line = session.get(OrderItem, line_id)
    order = session.get(Order, line.order_id) if line else None
    if not line or not order or order.branch_id != branch.id:
        raise HTTPException(status_code=404)
    line.kitchen_status = KitchenStatus.ready
    session.add(line)
    session.commit()
    return templates.TemplateResponse(request, "partials/kitchen_tickets.html",
                                      {"tickets": _tickets(session, branch)})

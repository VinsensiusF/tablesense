from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..db import get_session
from ..deps import STAFF, active_branch, require_roles
from ..models import Branch, Shift, User
from ..money import MoneyError, format_money, to_minor
from ..services import shifts as svc
from ..services.errors import POSError
from ..web import flash, templates

router = APIRouter(prefix="/shifts")
staff = require_roles(*STAFF)


@router.get("")
def shift_page(request: Request, user: User = Depends(staff), branch: Branch = Depends(active_branch),
               session: Session = Depends(get_session)):
    shift = svc.current_shift(session, branch.id)
    recent = session.exec(
        select(Shift).where(Shift.branch_id == branch.id, Shift.closed_at.is_not(None))
        .order_by(Shift.id.desc()).limit(10)
    ).all()
    return templates.TemplateResponse(
        request, "shifts/index.html",
        {"user": user, "branch": branch, "shift": shift, "summary": svc.summary(session, shift) if shift else None,
         "recent": recent},
    )


@router.post("/open")
def open_shift(request: Request, opening_float: str = Form("0"), user: User = Depends(staff),
               branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    try:
        svc.open_shift(session, branch.id, user, to_minor(opening_float or "0"))
        flash(request, "Shift opened", "success")
    except (POSError, MoneyError) as exc:
        flash(request, str(exc), "error")
    return RedirectResponse("/shifts", status_code=303)


@router.post("/close")
def close_shift(request: Request, counted_cash: str = Form(...), user: User = Depends(staff),
                branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    shift = svc.current_shift(session, branch.id)
    try:
        if not shift:
            raise POSError("No open shift")
        variance = svc.close_shift(session, shift, user, to_minor(counted_cash))
        word = "over" if variance > 0 else "short" if variance < 0 else "balanced"
        flash(request, f"Shift closed. Cash {word}: {format_money(abs(variance))}",
              "success" if variance == 0 else "error")
    except (POSError, MoneyError) as exc:
        flash(request, str(exc), "error")
    return RedirectResponse("/shifts", status_code=303)

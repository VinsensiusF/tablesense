from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..db import get_session
from ..deps import current_user
from ..models import Branch, Role, User
from ..security import verify_pin
from ..web import flash, templates

router = APIRouter()


@router.get("/login")
def login_page(request: Request, session: Session = Depends(get_session)):
    users = session.exec(select(User).where(User.active).order_by(User.name)).all()
    return templates.TemplateResponse(request, "login.html", {"users": users})


@router.post("/login")
def login(request: Request, user_id: int = Form(...), pin: str = Form(...), session: Session = Depends(get_session)):
    user = session.get(User, user_id)
    if not user or not user.active or not verify_pin(pin, user.pin_hash):
        flash(request, "Wrong PIN", "error")
        return RedirectResponse("/login", status_code=303)
    request.session.clear()
    request.session["uid"] = user.id
    target = "/kitchen" if user.role == Role.kitchen else "/pos"
    return RedirectResponse(target, status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.post("/branch")
def switch_branch(
    request: Request, branch_id: int = Form(...), user: User = Depends(current_user),
    session: Session = Depends(get_session),
):
    branch = session.get(Branch, branch_id)
    if user.branch_id is None and branch and branch.active:
        request.session["branch_id"] = branch.id
    return RedirectResponse(request.headers.get("referer") or "/pos", status_code=303)

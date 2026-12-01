from fastapi import Depends, HTTPException, Request
from sqlmodel import Session, select

from .db import get_session
from .models import Branch, Role, User


class LoginRequired(Exception):
    pass


def current_user(request: Request, session: Session = Depends(get_session)) -> User:
    uid = request.session.get("uid")
    user = session.get(User, uid) if uid else None
    if not user or not user.active:
        request.session.pop("uid", None)
        raise LoginRequired()
    return user


def require_roles(*roles: Role):
    def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="You don't have permission for this action")
        return user

    return dependency


STAFF = (Role.owner, Role.manager, Role.cashier)
MANAGERS = (Role.owner, Role.manager)


def active_branch(
    request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> Branch:
    """Staff are pinned to their branch; users without one (owner) pick a branch, stored in the session.
    A branch server only ever works as its own branch."""
    from . import sync

    if sync.role_of(session) == "node":
        node_branch = sync.node_branch_id(session)
        if node_branch:
            return session.get(Branch, node_branch)
    branch_id = user.branch_id or request.session.get("branch_id")
    branch = session.get(Branch, branch_id) if branch_id else None
    if not branch or not branch.active:
        branch = session.exec(select(Branch).where(Branch.active).order_by(Branch.id)).first()
        if not branch:
            raise HTTPException(status_code=500, detail="No branch configured. Run: python -m app.seed")
        request.session["branch_id"] = branch.id
    return branch

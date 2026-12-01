"""HQ sync API for branch servers, the sync status page, and node pairing."""
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from .. import sync
from ..db import get_session
from ..deps import MANAGERS, require_roles
from ..models import Branch, Role, User
from ..web import flash, templates

router = APIRouter()


def node_branch(request: Request, session: Session = Depends(get_session)) -> Branch:
    if sync.role_of(session) != "hq":
        raise HTTPException(status_code=404)
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    branch = sync.branch_for_token(session, token)
    if not branch:
        raise HTTPException(status_code=401, detail="Unknown branch server token")
    return branch


@router.post("/api/sync/push")
def api_push(payload: dict = Body(...), branch: Branch = Depends(node_branch),
             session: Session = Depends(get_session)):
    changes = payload.get("changes")
    if not isinstance(changes, list) or len(changes) > 1000:
        raise HTTPException(status_code=422, detail="changes must be a list of at most 1000 items")
    return sync.ingest(session, branch, changes)


@router.get("/api/sync/pull")
def api_pull(branch: Branch = Depends(node_branch), session: Session = Depends(get_session)):
    return sync.master_snapshot(session, branch)


@router.get("/sync")
def status_page(request: Request, user: User = Depends(require_roles(*MANAGERS)),
                session: Session = Depends(get_session)):
    role = sync.role_of(session)
    ctx = {"user": user, "role": role}
    if role == "node":
        ctx.update(sync.status(session))
    else:
        ctx["branches"] = session.exec(select(Branch).order_by(Branch.id)).all()
    return templates.TemplateResponse(request, "sync/status.html", ctx)


def _sync_now() -> dict:
    from ..db import engine

    with Session(engine) as s, sync.http_client() as http:
        return sync.sync_once(s, http)


@router.post("/sync/now")
async def sync_now(request: Request, user: User = Depends(require_roles(*MANAGERS))):
    if sync.settings.mode != "node":
        raise HTTPException(status_code=404)
    result = await run_in_threadpool(_sync_now)
    if result["error"]:
        flash(request, f"HQ not reachable, will keep retrying: {result['error']}", "error")
    else:
        flash(request, f"Synced: {result['pushed']} change(s) sent" + (", menu/staff updated" if result["pulled"] else ""),
              "success")
    return RedirectResponse("/sync", status_code=303)


@router.post("/sync/branches/{branch_id}/pair")
def pair(request: Request, branch_id: int, user: User = Depends(require_roles(Role.owner)),
         session: Session = Depends(get_session)):
    branch = session.get(Branch, branch_id)
    if not branch or sync.role_of(session) != "hq":
        raise HTTPException(status_code=404)
    token = sync.new_node_token(session, branch)
    flash(request, f"Token for {branch.name}'s server (shown once, put it in TS_NODE_TOKEN): {token}", "success")
    return RedirectResponse("/sync", status_code=303)


@router.post("/sync/branches/{branch_id}/unpair")
def unpair(request: Request, branch_id: int, user: User = Depends(require_roles(Role.owner)),
           session: Session = Depends(get_session)):
    branch = session.get(Branch, branch_id)
    if not branch:
        raise HTTPException(status_code=404)
    sync.disconnect_node(session, branch)
    flash(request, f"{branch.name} is now managed from HQ again", "success")
    return RedirectResponse("/sync", status_code=303)

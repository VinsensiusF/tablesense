"""Branch on-site server <-> HQ synchronisation.

Topology: each branch can run its own server (TS_MODE=node) on a mini PC in the shop.
Tills, kitchen screens and the clock-in kiosk talk to it over the shop's Wi-Fi, so an
internet outage doesn't stop service. HQ (TS_MODE=hq) is the cloud server the owner uses
for reports across branches.

Conflicts are avoided by design, not resolved after the fact: every row has exactly one
writer.
- Master data (menu, prices, staff, recipes, tables, suppliers, roster) is written only at
  HQ and *pulled* by nodes. A node refuses local edits to it.
- Transactions of a node branch (orders, payments, shifts, stock, purchases, attendance)
  are written only by that branch's node and *pushed* to HQ. HQ refuses local edits to them.
  The one exception is ingredient cost, which a node updates when it receives a delivery;
  HQ adopts it from the pushed price-history row.

Push uses a transactional outbox: the change and its outbox entry commit together, so a
crash can't lose one without the other. Entries are deleted only after HQ acknowledges
them, and HQ upserts by uuid, so re-sending after a lost acknowledgement is harmless.
"""
import hashlib
import json
import secrets
from datetime import date, datetime, time, timezone
from decimal import Decimal
from enum import Enum

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session as SASession
from sqlmodel import Session, select

from .config import settings
from .models import (
    AuditEvent,
    Branch,
    BreakEntry,
    Campaign,
    Category,
    DiningTable,
    Expense,
    Ingredient,
    IngredientCostChange,
    MenuItem,
    Modifier,
    MovementReason,
    Order,
    OrderItem,
    Payment,
    PaymentIntent,
    ProviderRefund,
    PurchaseOrder,
    PurchaseOrderLine,
    RecipeLine,
    Reservation,
    ScheduledShift,
    Shift,
    StockMovement,
    Supplier,
    SyncOutbox,
    SyncState,
    TimeEntry,
    User,
    utcnow,
)
from .services.errors import POSError

# Parents before children.
MASTER = [Branch, User, Category, MenuItem, Modifier, DiningTable, Supplier, Ingredient, RecipeLine, ScheduledShift,
          Campaign]
TRANSACTIONAL = [Shift, Order, OrderItem, Payment, PaymentIntent, ProviderRefund, TimeEntry, BreakEntry, PurchaseOrder,
                 PurchaseOrderLine, StockMovement, IngredientCostChange, AuditEvent, Reservation]
BY_TABLE = {m.__tablename__: m for m in MASTER + TRANSACTIONAL}
ORDER = {m.__tablename__: i for i, m in enumerate(MASTER + TRANSACTIONAL)}
NEVER_SENT = {"id", "node_token_hash"}
# Comma-separated id lists (not real foreign keys) that also need translating between databases.
ID_LISTS = {Campaign: {"branch_ids": Branch, "category_ids": Category, "item_ids": MenuItem}}
NODE_WRITABLE = {Ingredient: {"unit_cost", "last_cost"}}  # updated by deliveries received at the branch
PARENT = {OrderItem: ("order_id", Order), Payment: ("order_id", Order), PaymentIntent: ("order_id", Order),
          ProviderRefund: ("order_id", Order),
          PurchaseOrderLine: ("purchase_order_id", PurchaseOrder), BreakEntry: ("time_entry_id", TimeEntry)}
_MASTER_SET, _TX_SET = set(MASTER), set(TRANSACTIONAL)
_LABELS = {MenuItem: "The menu", Modifier: "The menu", Category: "The menu", User: "Staff", Branch: "Branches",
           DiningTable: "Tables", Supplier: "Suppliers", Ingredient: "Ingredients", RecipeLine: "Recipes",
           ScheduledShift: "The roster", Campaign: "Campaigns"}


class SyncReadOnly(POSError):
    """A write that belongs to the other side (HQ vs branch server)."""


class SyncError(Exception):
    pass


# ------------------------------------------------------------------ roles

_roles: dict = {}  # engine -> "hq" | "node"; tests run both sides in one process


def set_role(engine, role: str) -> None:
    _roles[engine] = role


def role_of(session: SASession) -> str:
    return _roles.get(session.get_bind(), settings.mode)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_node_token(session: Session, branch: Branch) -> str:
    """Create (or rotate) the token a branch server uses to talk to HQ. Shown once."""
    token = f"tsn_{secrets.token_urlsafe(32)}"
    branch.node_token_hash = hash_token(token)
    session.add(branch)
    session.commit()
    return token


def disconnect_node(session: Session, branch: Branch) -> None:
    branch.node_token_hash = None
    session.add(branch)
    session.commit()


def state(session: Session) -> SyncState:
    st = session.exec(select(SyncState)).first()
    if not st:
        st = SyncState()
        session.add(st)
        session.flush()
    return st


def node_branch_id(session: Session) -> int | None:
    st = session.exec(select(SyncState)).first()
    if not st or not st.branch_uuid:
        return None
    return session.exec(select(Branch.id).where(Branch.uuid == st.branch_uuid)).first()


def branch_id_of(session: Session, obj) -> int | None:
    if hasattr(obj, "branch_id"):
        return obj.branch_id
    if type(obj) in PARENT:
        fk, parent_model = PARENT[type(obj)]
        parent = session.get(parent_model, getattr(obj, fk))
        return branch_id_of(session, parent) if parent else None
    return None


def _changed_fields(obj) -> set[str]:
    return {a.key for a in sa_inspect(obj).attrs if a.history.has_changes()}


# ------------------------------------------------------------- write guard

@event.listens_for(SASession, "before_flush")
def _guard(session, flush_context, instances):
    if session.info.get("sync"):
        return
    role = role_of(session)
    with session.no_autoflush:
        if role == "node":
            node_branch = None
            for obj in list(session.new) + list(session.dirty) + list(session.deleted):
                cls = type(obj)
                if cls in _MASTER_SET:
                    if obj in session.dirty and _changed_fields(obj) <= NODE_WRITABLE.get(cls, set()):
                        continue
                    raise SyncReadOnly(f"{_LABELS.get(cls, 'This')} is managed on the HQ server. "
                                       "Change it there; it reaches this branch on the next sync.")
                if cls is Expense:
                    raise SyncReadOnly("Expenses are recorded on the HQ server.")
                if cls in _TX_SET:
                    node_branch = node_branch or node_branch_id(session)
                    bid = branch_id_of(session, obj)
                    transfer_in = cls is StockMovement and obj.reason == MovementReason.transfer_in
                    if node_branch and bid != node_branch and not transfer_in:
                        raise SyncReadOnly("This branch server only records its own branch.")
        else:
            managed: dict[int, bool] = {}
            for obj in list(session.new) + list(session.dirty) + list(session.deleted):
                if type(obj) not in _TX_SET:
                    continue
                bid = branch_id_of(session, obj)
                if bid is None:
                    continue
                if bid not in managed:
                    b = session.get(Branch, bid)
                    managed[bid] = bool(b and b.node_token_hash)
                if managed[bid]:
                    raise SyncReadOnly("This branch runs its own on-site server, which is the only place its "
                                       "sales, stock and attendance are recorded. Make this change there.")


# ------------------------------------------------------------------ outbox

@event.listens_for(SASession, "after_flush")
def _outbox(session, flush_context):
    if session.info.get("sync") or role_of(session) != "node":
        return
    rows = []
    for obj in session.new:
        if type(obj) in _TX_SET:
            rows.append({"table_name": obj.__tablename__, "row_uuid": obj.uuid, "deleted": False})
    for obj in session.dirty:
        if type(obj) in _TX_SET and session.is_modified(obj, include_collections=False):
            rows.append({"table_name": obj.__tablename__, "row_uuid": obj.uuid, "deleted": False})
    for obj in session.deleted:
        if type(obj) in _TX_SET:
            rows.append({"table_name": obj.__tablename__, "row_uuid": obj.uuid, "deleted": True})
    if rows:
        now = utcnow()
        session.connection().execute(sa.insert(SyncOutbox.__table__),
                                     [{**r, "error": "", "created_at": now} for r in rows])


# ----------------------------------------------------------- serialisation

def _fk_model(col):
    for fk in col.foreign_keys:
        return BY_TABLE.get(fk.column.table.name)
    return None


def _dump(v):
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, Enum):
        return v.value
    return v


def _load(col, v):
    if v is None:
        return None
    t = col.type
    if isinstance(t, sa.types.TypeDecorator):  # e.g. sqlmodel's UTCDateTime reports `object`
        t = t.impl if isinstance(t.impl, sa.types.TypeEngine) else t.impl()
    try:
        pt = t.python_type
    except NotImplementedError:
        return v
    if issubclass(pt, Enum):
        return pt(v)
    if pt is Decimal:
        return Decimal(str(v))
    if pt is datetime:
        dt = datetime.fromisoformat(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    if pt is date:
        return date.fromisoformat(v)
    if pt is time:
        return time.fromisoformat(v)
    return v


def serialize(session: Session, obj) -> dict:
    out = {}
    for col in obj.__table__.columns:
        if col.name in NEVER_SENT:
            continue
        v = getattr(obj, col.name)
        target = _fk_model(col)
        if target is not None and v is not None:
            v = session.exec(select(target.uuid).where(target.id == v)).one()
        elif col.name in ID_LISTS.get(type(obj), {}) and v:
            ref = ID_LISTS[type(obj)][col.name]
            ids = [int(x) for x in v.split(",") if x.strip().isdigit()]
            v = ",".join(session.exec(select(ref.uuid).where(ref.id.in_(ids))).all())
        out[col.name] = _dump(v)
    return out


class MissingReference(SyncError):
    pass


def apply_row(session: Session, model, data: dict):
    """Insert or update a row by uuid, translating foreign keys from uuids to local ids."""
    fields = {}
    for col in model.__table__.columns:
        if col.name in NEVER_SENT or col.name == "uuid" or col.name not in data:
            continue
        v = _load(col, data[col.name])
        target = _fk_model(col)
        if target is not None and v is not None:
            local = session.exec(select(target.id).where(target.uuid == v)).first()
            if local is None:
                raise MissingReference(f"{col.name} points to an unknown {target.__tablename__}")
            v = local
        elif col.name in ID_LISTS.get(model, {}) and v:
            ref = ID_LISTS[model][col.name]
            uuids = [x for x in v.split(",") if x]
            local_ids = session.exec(select(ref.id).where(ref.uuid.in_(uuids))).all()
            if len(local_ids) != len(set(uuids)):
                raise MissingReference(f"{col.name} points to an unknown {ref.__tablename__}")
            v = ",".join(str(i) for i in sorted(local_ids))
        fields[col.name] = v
    obj = session.exec(select(model).where(model.uuid == data["uuid"])).first()
    created = obj is None
    if created:
        obj = model(uuid=data["uuid"], **fields)
    else:
        for k, v in fields.items():
            setattr(obj, k, v)
    session.add(obj)
    session.flush()
    return obj, created


# ---------------------------------------------------------------- HQ side

def branch_for_token(session: Session, token: str) -> Branch | None:
    if not token:
        return None
    return session.exec(select(Branch).where(Branch.node_token_hash == hash_token(token))).first()


def master_snapshot(session: Session, branch: Branch) -> dict:
    tables = {m.__tablename__: [serialize(session, o) for o in session.exec(select(m).order_by(m.id))]
              for m in MASTER}
    version = hashlib.sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()[:16]
    return {"branch_uuid": branch.uuid, "version": version, "tables": tables}


def ingest(session: Session, branch: Branch, changes: list[dict]) -> dict:
    """Apply a node's pushed changes. Each change is applied in its own savepoint, so one
    bad row is rejected without blocking the rest. Returns acknowledged and rejected outbox ids."""
    session.info["sync"] = True
    accepted, rejected = [], {}
    upserts = sorted((c for c in changes if not c.get("deleted")), key=lambda c: ORDER.get(c["table"], 999))
    deletes = sorted((c for c in changes if c.get("deleted")), key=lambda c: -ORDER.get(c["table"], -1))
    for c in upserts + deletes:
        ids = c["ids"]
        model = BY_TABLE.get(c["table"])
        if model not in _TX_SET:
            rejected.update({i: f"{c['table']} isn't accepted from a branch server" for i in ids})
            continue
        sp = session.begin_nested()
        try:
            if c.get("deleted"):
                obj = session.exec(select(model).where(model.uuid == c["uuid"])).first()
                if obj is not None:
                    _check_branch(session, branch, obj)
                    session.delete(obj)
                    session.flush()
            else:
                obj, created = apply_row(session, model, c["row"])
                _check_branch(session, branch, obj)
                if created and model is IngredientCostChange:
                    _adopt_cost(session, obj)
            sp.commit()
            accepted += ids
        except (SyncError, sa.exc.IntegrityError, ValueError, KeyError, TypeError) as exc:
            sp.rollback()
            rejected.update({i: str(exc)[:200] for i in ids})
    session.commit()
    return {"accepted": accepted, "rejected": rejected}


def _check_branch(session: Session, branch: Branch, obj) -> None:
    bid = branch_id_of(session, obj)
    if bid != branch.id and not (isinstance(obj, StockMovement) and obj.reason == MovementReason.transfer_in):
        raise SyncError("row belongs to another branch")


def _adopt_cost(session: Session, change: IngredientCostChange) -> None:
    ing = session.get(Ingredient, change.ingredient_id)
    ing.unit_cost = change.new_avg
    ing.last_cost = change.purchase_price
    session.add(ing)


# -------------------------------------------------------------- node side

PUSH_BATCH = 200


def _ok(resp) -> dict:
    if resp.status_code != 200:
        raise SyncError(f"HQ answered {resp.status_code}: {resp.text[:200]}")
    return resp.json()


def push(session: Session, http) -> int:
    """Send queued changes until the outbox is empty. Returns rows acknowledged."""
    sent = 0
    while True:
        entries = session.exec(select(SyncOutbox).where(SyncOutbox.error == "").order_by(SyncOutbox.id)
                               .limit(PUSH_BATCH)).all()
        if not entries:
            return sent
        grouped: dict[tuple[str, str], list[SyncOutbox]] = {}
        for e in entries:
            grouped.setdefault((e.table_name, e.row_uuid), []).append(e)
        changes = []
        for (table, uuid), group in grouped.items():
            model = BY_TABLE[table]
            obj = session.exec(select(model).where(model.uuid == uuid)).first()
            ids = [e.id for e in group]
            if obj is None:  # deleted locally since (or created and deleted while offline)
                changes.append({"ids": ids, "table": table, "uuid": uuid, "deleted": True})
            else:
                changes.append({"ids": ids, "table": table, "uuid": uuid, "deleted": False,
                                "row": serialize(session, obj)})
        result = _ok(http.post("/api/sync/push", json={"changes": changes}))
        done = set(result.get("accepted", []))
        rejected = {int(k): v for k, v in result.get("rejected", {}).items()}
        for e in entries:
            if e.id in done:
                session.delete(e)
            elif e.id in rejected:
                e.error = rejected[e.id] or "rejected"
                session.add(e)
        session.info["sync"] = True  # bookkeeping only; don't queue it
        session.commit()
        session.info["sync"] = False
        sent += len(done)
        if not done and not rejected:
            raise SyncError("HQ acknowledged nothing")


def pull(session: Session, http) -> bool:
    """Fetch master data from HQ. Returns True if anything changed."""
    data = _ok(http.get("/api/sync/pull"))
    st = state(session)
    if data["version"] == st.master_version and st.branch_uuid == data["branch_uuid"]:
        return False
    session.info["sync"] = True
    try:
        seen: dict[str, set[str]] = {}
        for model in MASTER:
            rows = data["tables"].get(model.__tablename__, [])
            seen[model.__tablename__] = {r["uuid"] for r in rows}
            for row in rows:
                apply_row(session, model, row)
        # Rows removed at HQ (e.g. a recipe line). Rows still referenced by history stay.
        for model in reversed(MASTER):
            for obj in session.exec(select(model)).all():
                if obj.uuid not in seen[model.__tablename__]:
                    sp = session.begin_nested()
                    try:
                        session.delete(obj)
                        session.flush()
                        sp.commit()
                    except sa.exc.IntegrityError:
                        sp.rollback()
        st.branch_uuid = data["branch_uuid"]
        st.master_version = data["version"]
        session.add(st)
        session.commit()
    finally:
        session.info["sync"] = False
    return True


def sync_once(session: Session, http) -> dict:
    """Push first (so HQ has our cost changes), then pull. Never raises: failures are
    recorded on SyncState and retried next round."""
    st = state(session)
    st.last_attempt_at = utcnow()
    result = {"pushed": 0, "pulled": False, "error": ""}
    try:
        result["pushed"] = push(session, http)
        st = state(session)
        st.last_push_at = utcnow()
        result["pulled"] = pull(session, http)
        st = state(session)
        st.last_pull_at = utcnow()
        st.last_error = ""
    except Exception as exc:  # network down, HQ down, bad answer: all just mean "try later"
        session.rollback()
        st = state(session)
        st.last_attempt_at = utcnow()
        st.last_error = f"{type(exc).__name__}: {exc}"[:300]
        result["error"] = st.last_error
    session.info["sync"] = True
    session.add(st)
    session.commit()
    session.info["sync"] = False
    return result


def http_client():
    import httpx

    return httpx.Client(base_url=settings.hq_url.rstrip("/"), timeout=20,
                        headers={"Authorization": f"Bearer {settings.node_token}"})


def status(session: Session) -> dict:
    st = session.exec(select(SyncState)).first()
    pending = session.exec(select(sa.func.count()).select_from(SyncOutbox).where(SyncOutbox.error == "")).one()
    parked = session.exec(select(SyncOutbox).where(SyncOutbox.error != "").order_by(SyncOutbox.id)).all()
    oldest = session.exec(select(SyncOutbox.created_at).where(SyncOutbox.error == "")
                          .order_by(SyncOutbox.id)).first()
    return {"state": st, "pending": pending, "parked": parked, "oldest_pending": oldest,
            "online": bool(st and not st.last_error and st.last_pull_at),
            "configured": bool(settings.hq_url and settings.node_token)}


def as_utc(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

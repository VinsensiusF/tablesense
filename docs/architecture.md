# Architecture

[← Back to README](../README.md)

## Layers

```mermaid
flowchart LR
    subgraph Clients
        T[Tablets / PCs<br/>POS, kitchen, clock-in]
        G[Guest phones<br/>table QR]
    end
    subgraph App["FastAPI app"]
        R[routers/<br/>HTTP, auth, roles]
        S[services/<br/>business rules]
        AI[services/ai.py<br/>read-only tools]
        SY[sync.py<br/>outbox + guards]
    end
    DB[(PostgreSQL<br/>SQLite in dev / branch)]
    C[Claude API]
    PG[Midtrans / Xendit]
    P[ESC/POS printers<br/>TCP 9100]

    T -- HTML + HTMX --> R
    G -- HTML --> R
    R --> S --> DB
    R --> AI --> C
    AI --> S
    S --> SY --> DB
    R --> PG
    R --> P
```

- **Routers** handle HTTP, sessions and role checks only.
- **Services** hold every business rule (pricing, stock, attendance, costing, loss rules) as plain functions over a database session. That makes them easy to test (80 tests run in about 20 s) and reusable from the AI tools, seeds and sync.
- **Templates** are server-rendered Jinja2 with HTMX for partial updates. There's no JavaScript build step, and HTMX and Pico CSS are vendored, so the UI works without internet.

## Multi-site topology: offline branch servers

```mermaid
flowchart TB
    subgraph Branch["Branch (shop Wi-Fi)"]
        D[Tills, KDS, kiosk, printers] --> N[Branch server<br/>TS_MODE=node<br/>SQLite + outbox]
    end
    subgraph Cloud
        H[HQ server<br/>TS_MODE=hq<br/>PostgreSQL]
    end
    N -- "push: orders, payments, stock, attendance<br/>(idempotent upsert by uuid)" --> H
    H -- "pull: menu, prices, staff, recipes, roster" --> N
```

**One writer per row, so there's nothing to merge.**
- HQ owns master data, and branch servers only read it.
- A branch server owns its branch's transactions, and HQ only reads them.
- A single `before_flush` guard enforces this at the ORM level, so every route is covered, including ones written later.

**Transactional outbox.**
- An `after_flush` hook writes an outbox row in the *same* transaction as the sale, so a crash can't keep one without the other.
- The sync loop pushes outbox rows in order. HQ applies each in its own savepoint and acknowledges by id.

**Idempotency.**
- Every synced row has a uuid, and foreign keys travel as uuids.
- HQ upserts by uuid, so a re-send after a lost acknowledgement overwrites identical data instead of duplicating it. `tests/test_sync.py` covers outage, lost acks, updates, deletes and rejected rows.

**Poison rows don't block the queue.** A row HQ rejects is parked with its reason and shown on the Sync page.

## Money, cost and time

- **Money is stored as integer minor units** (rupiah, cents) and formatted per locale. There are no floats anywhere near a bill.
- **Prices and costs are snapshotted.**
  - An order line copies the dish name, price and ingredient cost when it's sold.
  - Each stock movement copies the unit cost.
  - Changing the menu or a supplier price never rewrites history.
- **Stock is a ledger.**
  - On-hand stock is the sum of movements, and a physical count posts a correction.
  - That makes "unexplained loss" a simple sum over count corrections (the stock variance report).
- **Live margins** judge each dish on the higher of its average cost and its latest delivery price, so a price spike shows the day it arrives.
- **Times are stored in UTC**, and the restaurant's timezone is applied at the edges (`app/timeutil.py`).

## AI without risk

The assistant never touches SQL. Claude can only call seven strict, read-only, branch-scoped tools that reuse the reporting services, so any number it quotes can be traced to a report. Forecasts, menu engineering and margin alerts are plain Python and work with no API key.

## Payments

`app/payments.py` defines a small provider interface with three implementations:
- **Midtrans** (QRIS charge plus SHA-512 signed webhook)
- **Xendit** (dynamic QR plus callback token)
- **Mock** (simulate button)

Status arrives by webhook *or* by polling, so it also works on a branch server that the internet can't reach. Recording a payment is idempotent, and online payments only land in an open cash shift.

## Security notes

- PINs are hashed with PBKDF2, and 5 wrong tries lock the account with backoff.
- Sessions are signed and `SameSite=Lax`, and the app refuses to start in production with the default secret.
- Branch server tokens are stored as hashes and only allow writes for their own branch.
- Guest QR tokens are random per table and can be rotated, and guest orders are rate-limited.

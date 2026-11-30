# TableSense

**An AI-powered point of sale for restaurants.** It covers table service, the kitchen display, cash shifts and multi-branch back-office, built with Python and designed to grow into inventory, staff attendance, financial reporting and AI insights.

> Status: **Phase 3 of 6.** Core sales, inventory and staff attendance are done: tables, orders, split payments, receipts, cash drawer reconciliation, recipe-based stock deduction, purchasing, food-cost tracking, a PIN clock station, rosters and attendance/labor-cost reports.

![Order screen](docs/order-screen.png)

## Features

| Area | What it does |
|---|---|
| **Floor** | Live table map (free/busy with running total), takeaway and delivery orders |
| **Ordering** | Menu by category, modifiers with price add-ons, notes, and one-tap quantity changes (HTMX, no page reloads) |
| **Kitchen display** | "Send to kitchen" pushes lines to a self-refreshing kitchen board; cooks mark items ready |
| **Payments** | Cash (with change), card, QR/e-wallet, transfer; split a bill across several payments |
| **Tax & service** | Configurable tax (e.g. Indonesian PB1 on top, or EU VAT included in prices) and optional service charge |
| **Cash shifts** | Open with a float, see takings by method, and close with a counted-cash variance (over/short) |
| **Receipts** | 80 mm thermal-printer layout, printed from the browser |
| **Roles** | Owner, manager, cashier and kitchen with fast PIN login; manager-only discounts and voids |
| **Multi-branch** | Branches with their own tables, staff, shifts and stock; the owner switches between them |

### Inventory (Phase 2)

| Area | What it does |
|---|---|
| **Recipes** | Each dish (and each modifier, e.g. "Extra shot") lists the ingredients one portion uses |
| **Auto-deduct** | When a bill is fully paid, its ingredients are deducted from that branch's stock in the same transaction |
| **Food cost %** | Ingredient cost against menu price for every dish, flagged above 35% |
| **Stock ledger** | Every change (sale, purchase, waste, count, transfer) is a row, so on-hand stock is always explainable |
| **Counts & waste** | Enter a physical count and the difference is booked as a correction; log waste with a reason |
| **Purchase orders** | Draft → ordered → received; "fill with low-stock items" tops each ingredient up to its par level |
| **Average cost** | Receiving a delivery updates each ingredient's weighted-average cost, so food cost follows real prices |
| **Transfers** | Move stock between branches (central kitchen → outlet) |

![Food cost](docs/food-cost.png)

### Staff attendance (Phase 3)

| Area | What it does |
|---|---|
| **Clock station** | A shared tablet at `/clock`: pick your name, enter your PIN, then clock in, start or end a break, or clock out |
| **Roster** | A weekly shift grid per branch, with overnight shifts (18:00–02:00) and "copy last week" |
| **Attendance report** | Hours worked (breaks excluded) against scheduled hours, late arrivals beyond a grace period, absences and attendance rate per person |
| **Labor cost** | Hours × each person's hourly rate, ready for the labor-cost % KPI in Phase 4 |
| **Corrections** | Managers fix forgotten punches, with a required reason; who edited and why is kept on the record |
| **Alerts** | Shifts open for more than 16 hours are flagged as a likely missing clock-out |
| **CSV export** | One click for payroll or a spreadsheet |
| **Local time** | Everything is stored in UTC and shown in the restaurant's timezone (`TS_TIMEZONE`, default Asia/Jakarta) |

![Attendance report](docs/attendance-report.png)

## Architecture

```
Browser (tablet / PC)  ──HTML + HTMX──▶  FastAPI (Jinja2 templates)
                                            │  routers/   HTTP + auth/roles
                                            │  services/  business rules (pure, tested)
                                            ▼
                                      SQLModel ──▶ PostgreSQL (prod) / SQLite (dev)
```

Some of the design choices:

- **HTMX and Pico CSS are bundled in `app/static/vendor`**, not loaded from a CDN, so the till keeps working when the restaurant internet is flaky.
- **Server-rendered HTML + HTMX instead of a React SPA.** There's one codebase, no JS build step, and a single container to deploy. HTMX swaps just the ticket panel when you tap a dish, so it still feels instant.
- **Money is stored as integers in the currency's smallest unit.** Floats can't represent `0.1` exactly, and a POS must never be off by a rupiah or a cent.
- **Order lines copy their name and price at sale time.** Editing the menu later never rewrites past sales or reports.
- **Stock is a ledger, not a number.** On-hand stock is the sum of `StockMovement` rows, like a bank balance is the sum of its statement, so it never silently drifts and every number can be traced back to a sale, delivery or count.
- **Stock may go negative.** The till never refuses a sale because a count was off; a negative balance is the signal that a recount is due.
- **Times are stored in UTC, and people see local time.** "Late" and "today" depend on the restaurant's clock, so every conversion goes through `app/timeutil.py`, and a branch in another timezone is a config change.
- **Business rules live in `app/services/`** and are separate from HTTP, so they're easy to test and reuse for a future API or mobile app.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python -m app.seed --owner-pin 1234 --demo   # demo menu, recipes and stock; PINs: manager 2222, cashier 1111, kitchen 3333
uvicorn app.main:app --reload
```

Open http://localhost:8000. Run the tests with `pytest`.

## Deploy (about €4–5 a month)

Use a small VPS (e.g. Hetzner CX22) with Docker installed:

```bash
cp .env.example .env    # set TS_SECRET_KEY, TS_BUSINESS_NAME, POSTGRES_PASSWORD, TS_HTTPS_ONLY=true
docker compose up -d --build
docker compose exec app python -m app.seed --owner-pin <your-pin>
```

Put Caddy or Cloudflare Tunnel in front for HTTPS. Avoid free tiers that sleep, because a 30-second cold start at checkout isn't acceptable.

## Configuration

Settings come from environment variables prefixed with `TS_` (see `.env.example`):

| Setting | Indonesia (default) | Spain example |
|---|---|---|
| `TS_CURRENCY_SYMBOL` | `Rp` | `€` |
| `TS_CURRENCY_DECIMALS` | `0` | `2` |
| `TS_THOUSANDS_SEPARATOR` / `TS_DECIMAL_SEPARATOR` | `.` / `,` | `.` / `,` |
| `TS_TAX_LABEL` / `TS_TAX_RATE` | `PB1` / `0.10` | `IVA` / `0.10` |
| `TS_TAX_INCLUSIVE` | `false` (added on top) | `true` (included in price) |
| `TS_SERVICE_CHARGE_RATE` | `0`–`0.10` | `0` |
| `TS_TIMEZONE` | `Asia/Jakarta` | `Europe/Madrid` |
| `TS_LATE_GRACE_MINUTES` | `5` | `5` |

## Roadmap

1. ~~Core sales~~ ✅
2. ~~Inventory and logistics~~ ✅
3. ~~Staff attendance~~ ✅
4. **Finance and KPIs:** daily P&L, payment mix, top items, and per-branch dashboards (average ticket, food cost %, labor cost %)
5. **AI:** "ask your sales data" in plain language, daily owner briefings, demand forecasts and reorder suggestions
6. **Extras:** ESC/POS direct printing, offline mode and Alembic migrations

## License

MIT

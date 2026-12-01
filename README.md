# TableSense

**An AI-powered point of sale for restaurants, built with Python.** It covers table service, the kitchen display, cash shifts, inventory with live dish margins, staff attendance, financial reporting with multi-branch KPIs and AI insights. Branches can run their own on-site server, so service continues through internet outages.

> Status: **all 6 roadmap phases done.**

![Financial dashboard](docs/dashboard.png)

## Features

| Area | What it does |
|---|---|
| **Floor** | Live table map (free/busy with running total), takeaway and delivery orders |
| **Ordering** | Menu by category, modifiers with price add-ons, notes, and one-tap quantity changes (HTMX, no page reloads) |
| **Kitchen display** | "Send to kitchen" pushes lines to a self-refreshing kitchen board; cooks mark items ready |
| **Payments** | Cash (with change), card, QR/e-wallet, transfer; split a bill across several payments |
| **Tax & service** | Configurable tax (e.g. Indonesian PB1 on top, or EU VAT included in prices) and optional service charge |
| **Cash shifts** | Open with a float, see takings by method, and close with a counted-cash variance (over/short) |
| **Receipts** | 80 mm thermal-printer layout, printed from the browser or straight to a network printer |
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

### Financial summary and branch KPIs (Phase 4)

| Area | What it does |
|---|---|
| **Dashboard** | Net sales, orders, average ticket and operating profit, each compared with the previous period |
| **Cost KPIs** | Food cost %, labor cost %, **prime cost %** (food + labor, the number restaurant owners watch most) and sales per labor hour |
| **P&L** | Net sales − recipe COGS − waste − labor − expenses = operating profit, with CSV export |
| **Trends** | Net sales by day and by hour of day (to find your busiest times), as lightweight server-rendered SVG |
| **Mix** | Top dishes, payment methods, and dine-in vs takeaway with spend per guest |
| **Branch KPIs** | Side-by-side table of every branch, flagging figures above restaurant targets |
| **Expenses** | Rent, utilities, fixed salaries, fees, etc. per branch, feeding the P&L |
| **Honesty check** | Warns when dishes without recipes make food cost look better than it is |

![Branch KPIs](docs/branch-kpis.png)

### AI insights (Phase 5)

| Area | What it does | Needs API key? |
|---|---|---|
| **Ask your data** | Chat with Claude about sales, costs, stock and staff ("Why was Tuesday slow?", "Who was late most this month?") | Yes |
| **Daily briefing** | A short morning summary of yesterday vs last week, cost health, low stock, staff issues and what to prep for tomorrow, cached once per day | Yes |
| **Demand forecast** | Expected portions per dish for the next 1–7 days, from the same weekday over the last 4 weeks | No |
| **Smart reorder** | Forecast × recipes − stock on hand = what to buy; one click creates a draft purchase order per supplier | No |
| **Menu engineering** | Stars, plowhorses, puzzles and dogs (Kasavana & Smith) with a concrete action for each | No |

**How the assistant stays safe and accurate:** Claude never touches the database. It can only call seven read-only, pre-aggregated tools (`app/services/ai.py`), which reuse the same code as the dashboards, so every number it quotes is one you can find on a report. Managers' tools are scoped to their own branch. The default model is **Claude Haiku 5.5** (a question costs a fraction of a cent), and the AI page shows this month's call count and estimated cost.

![Menu engineering](docs/menu-engineering.png)

![Order screen](docs/order-screen.png)

### Costing and live margins

| Question | Answer |
|---|---|
| **Is COGS calculated per sale?** | Yes. When a bill is paid, each line stores `unit_cost` (dish plus modifiers at that moment's ingredient cost), and every stock movement stores the unit cost too. Reports read these snapshots, so a later price rise never rewrites last month's margin. |
| **What happens when a supplier raises prices?** | Receiving a purchase order updates the weighted-average cost, records the paid price in a price history, and flashes what moved ("Chicken +84%. 1 dish now over food-cost target: Ayam Bakar Madu"). |
| **How are margins kept current?** | *Inventory → Recipes & margins* shows each dish's average cost (stock on the shelf) and latest cost (last delivery price). A dish is judged on the higher of the two, so a spike shows the day it's received instead of weeks later. |
| **What do I do about it?** | Dishes over target (`TS_TARGET_FOOD_COST_PCT`, default 33%, or a per-dish target) get a suggested price, rounded up to `TS_PRICE_ROUNDING` and including tax if your prices do, plus a one-click button to apply it. Alerts also appear on the dashboard and in the AI briefing. |

![Recipes and margins](docs/margins.png)

### Guest QR ordering and QRIS

Each table gets a QR code (*Tables → Print table QR codes*). Guests scan it, browse the menu on their phone, add modifiers and notes, and send the order. Staff see a 📱 badge on the floor, check the order and tap *Send to kitchen*, or set `TS_QR_AUTO_SEND=true` to skip that step. Guests can then pay the bill with QRIS. Behind it is a small provider interface (`app/payments.py`) with **Midtrans** and **Xendit** implementations plus a **mock** for testing. Payment is confirmed by the gateway's signed webhook *or* by polling its status API, so it also works on a branch server that the internet can't reach. Payments are recorded once, however many times the gateway reports them.

Safeguards: codes are random and can be regenerated per table, a phone can send at most 3 orders a minute and 30 items each, and online payment only appears while a cash shift is open, so every payment lands in a shift.

<img src="docs/guest-order.png" alt="Guest ordering on a phone" width="300">

### Loss prevention, variance, menu actions and tips

| Area | What it does |
|---|---|
| **Loss prevention** (Reports) | Per cashier: voids, discounts, **items removed after the kitchen had them**, and cash over/short, each compared with the team's rate. Someone is flagged at 3+ events and 2× the team rate, or 2+ short shifts. Every event is logged with who did it and whose bill it was. |
| **Stock variance** (Inventory) | Recipe usage vs what counts found, giving the unexplained loss in kg and rupiah per ingredient, separate from recorded waste. Flagged above 5%. |
| **Menu engineering actions** (AI insights) | Each dish gets a next step with a number on it, such as "Raise to Rp 60.000: +Rp 220.000 profit a month even if 5% fewer are ordered". It also suggests what to promote and what to drop, with one-click apply. |
| **Tips & service charge** (Attendance) | Pool = service charge × staff share + tips. It's split by clocked hours × role weight, in whole rupiah that add up exactly, with CSV export for payroll. |

![Loss prevention](docs/loss-prevention.png)

### Offline branch servers

Each branch can run its own TableSense server on a small PC in the shop (a used mini PC or a Raspberry Pi 5 is enough). Tills, kitchen screens and the clock-in kiosk talk to it over the shop Wi-Fi, so **an internet outage doesn't stop service**: orders, kitchen tickets, payments, stock and clock-ins all keep working. When the connection returns, everything syncs to HQ automatically.

```
 Branch (shop Wi-Fi)                                   Cloud
 ┌───────────────────────────────┐                ┌──────────────────────┐
 │ tablets, KDS, clock kiosk     │                │ HQ server (TS_MODE=hq)│
 │        │                      │  push changes  │  all branches,       │
 │        ▼                      │ ─────────────▶ │  reports, AI         │
 │ branch server (TS_MODE=node)  │ ◀───────────── │                      │
 │  own database + outbox        │  pull menu,    └──────────────────────┘
 └───────────────────────────────┘  staff, prices
```

**Why it can't create duplicates or conflicts:** every row has exactly one writer. HQ owns master data (menu, prices, staff, recipes, tables, suppliers, roster), and the branch server only reads it. The branch server owns its branch's transactions, and HQ only reads them. Each change is written to an outbox *in the same database transaction* as the sale itself, so a power cut can't lose one without the other. Rows carry a uuid and HQ upserts by uuid, so if the acknowledgement gets lost and the branch re-sends, HQ just overwrites the row with identical data. A row HQ refuses is parked on the Sync page instead of blocking the queue.

Setup: on HQ open **Sync → Pair a server** for the branch and copy the token. On the branch PC set `TS_MODE=node`, `TS_HQ_URL=https://your-hq` and `TS_NODE_TOKEN=<token>`, then start it with an empty database; it pulls everything it needs within seconds. Every page shows a banner while the branch is offline, with the number of changes waiting.

Limits: card terminals and QRIS need their own connection, so take cash or record those payments later during an outage. Expenses are entered on HQ. A branch without its own server works straight from HQ, as before; a service worker shows a clear "can't reach the server" page instead of a browser error. For guest QR ordering at a branch with its own server, put the QR links on the shop guest Wi-Fi (`TS_PUBLIC_URL=http://<mini-pc-ip>:8000`) and the menu keeps working offline too; online payment still needs internet.

### Operations (Phase 6)

| Area | What it does |
|---|---|
| **Kitchen and receipt printers** | Prints straight to network thermal printers (ESC/POS on port 9100: Epson TM, Xprinter, Rongta, etc.) with no driver or print dialog. Sending an order prints a big-type kitchen ticket with modifiers and notes. A printer that's off shows a warning but never blocks the order. |
| **PIN lockout** | 5 wrong PINs lock that account for 5 minutes, then 10, 20, up to an hour. This applies to the login and to the clock-in kiosk. |
| **Database migrations** | Alembic. The app applies pending migrations itself on start, so upgrading is just `git pull` plus a restart. A test fails if a model changes without a migration. |
| **HTTPS and backups** | Caddy in `docker-compose.yml` gets and renews the certificate automatically. `scripts/backup.sh` takes a nightly `pg_dump` and keeps 14 days. |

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
- **Charts are inline SVG rendered on the server.** There's no chart library or JS bundle, so they work offline and print cleanly; the raw numbers are one click away in a table view.
- **Branch servers sync through an outbox, with one writer per row** (see *Offline branch servers*). Many POS systems try to merge two-way edits; refusing them on the wrong side is simpler and can't corrupt data.
- **Business rules live in `app/services/`** and are separate from HTTP, so they're easy to test and reuse for a future API or mobile app.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python -m app.seed --owner-pin 1234 --demo   # demo menu, stock, staff and 60 days of sales for 2 branches (~1 min); PINs: manager 2222, cashier 1111, kitchen 3333
uvicorn app.main:app --reload
```

Open http://localhost:8000. Run the tests with `pytest`. After changing `app/models.py`, run `alembic revision --autogenerate -m "what changed"`.

## Deploy (about €4–5 a month)

**HQ (cloud):** use a small VPS (e.g. Hetzner CX22) with Docker, and point a domain at it.

```bash
cp .env.example .env    # set TS_SECRET_KEY, TS_BUSINESS_NAME, TS_DOMAIN, POSTGRES_PASSWORD
docker compose up -d --build                     # PostgreSQL + TableSense + Caddy (HTTPS)
docker compose exec app python -m app.seed --owner-pin <your-pin>
crontab -e   # 30 3 * * * cd /opt/tablesense && ./scripts/backup.sh >> backups/backup.log 2>&1
```

Avoid free tiers that sleep, because a 30-second cold start at checkout isn't acceptable. Copy `backups/` off the server too (rclone to Google Drive or Backblaze B2 is free at this size).

**Branch server (optional, for offline resilience):** any always-on PC in the shop with Docker. A used mini PC costs about Rp 1–1.5 jt one-off. Put it on a small UPS together with the router.

```bash
cp .env.example .env    # set TS_HQ_URL and TS_NODE_TOKEN (HQ → Sync → Pair a server)
docker compose -f docker-compose.node.yml up -d --build
```

Give the mini PC a fixed IP on the router, and open `http://<that-ip>:8000` on the tablets. Printers go on the same network.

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
| `TS_ANTHROPIC_API_KEY` | optional, enables the assistant and briefing | |
| `TS_AI_MODEL` / `TS_AI_LANGUAGE` | `claude-haiku-5-5` / `Bahasa Indonesia` | `claude-haiku-5-5` / `Spanish` |
| `TS_TARGET_FOOD_COST_PCT` | `33` | `30` |
| `TS_PRICE_ROUNDING` (minor units) | `500` (Rp 500) | `10` (€0.10) |
| `TS_RECEIPT_PRINTER` / `TS_KITCHEN_PRINTER` | `192.168.1.50:9100` (empty = browser print) | |
| `TS_PRINTER_WIDTH` | `48` (80 mm) or `32` (58 mm) | |
| `TS_PAYMENT_PROVIDER` | empty (off), `mock`, `midtrans` or `xendit` | |
| `TS_QR_AUTO_SEND` / `TS_PUBLIC_URL` | `false` / your HQ URL | |
| `TS_SERVICE_CHARGE_STAFF_SHARE` / `TS_TIP_WEIGHTS` | `1.0` / `manager=1.5,cashier=1,kitchen=1` | |
| `TS_MODE` | `hq` (cloud or single site) or `node` (branch server) | |
| `TS_HQ_URL` / `TS_NODE_TOKEN` / `TS_SYNC_INTERVAL_SECONDS` | branch server only | `30` |

## Roadmap

1. ~~Core sales~~ ✅
2. ~~Inventory and logistics~~ ✅
3. ~~Staff attendance~~ ✅
4. ~~Finance and KPIs~~ ✅
5. ~~AI insights~~ ✅ plus live costing and margins
6. ~~Offline branch servers, printing, migrations, HTTPS and backups~~ ✅

Batch 2 (done): loss prevention, stock variance, QR ordering with QRIS, menu engineering actions, tip sharing. Ideas next: delivery-app consolidation (GoFood/GrabFood/ShopeeFood) and WhatsApp loyalty.

## License

MIT

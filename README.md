# TableSense

**An offline-first, AI-assisted point of sale for restaurants, built in Python.**

TableSense runs a restaurant group end to end: table service and the kitchen display, cash shifts, inventory with live dish margins, staff attendance and payroll hours, multi-branch KPIs, QR table ordering with QRIS payments, a promotions engine, reservations with WhatsApp messaging, and loss prevention, in English or Bahasa Indonesia. Each branch can run its own on-site server, so service carries on through an internet outage and syncs up when the line comes back.

[![Tests](https://github.com/VinsensiusF/tablesense/actions/workflows/tests.yml/badge.svg)](https://github.com/VinsensiusF/tablesense/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white)
![HTMX](https://img.shields.io/badge/HTMX-no%20build%20step-3366CC)
![Ruff](https://img.shields.io/badge/lint-ruff-D7FF64)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

![Financial dashboard](docs/dashboard.png)

## Why it's interesting

Most POS demos stop at "add item, take payment". TableSense goes after the problems that actually cost a restaurant money:

| Problem | How TableSense handles it |
|---|---|
| **The internet drops mid-service** | Each branch can run a node server with SQLite. A transactional outbox and idempotent uuid upserts push sales to HQ when the line is back, with no duplicates and nothing to merge, because every row has exactly one writer. |
| **Ingredient prices move, menu prices don't** | Every sale snapshots its unit cost. Weighted-average cost updates on each purchase, and the margins page flags dishes that slipped past their target food-cost %, with a rounded suggested price you can apply in one tap. |
| **Shrinkage and staff theft** | Voids, discounts, refunds, items removed after sending, and short cash drawers are audited. Staff whose rate is ≥2× the team's are flagged, and stock-count variance shows where ingredients disappear. |
| **Managers don't read reports** | A Claude-powered assistant answers questions about sales, stock and staff using read-only tools over the same service layer, and writes a daily briefing with concrete menu actions. |
| **Promotions that leak money** | One campaign engine covers happy hours, promo codes, buy-X-get-Y and combo prices, with schedules, scope, minimum spend, limits and stacking rules. Promo codes feed the loss report, which points out a code typed mostly by one cashier. |
| **No-shows and walk-out queues** | Bookings that can't double-book a table, a waitlist that tracks real wait times, and one-tap WhatsApp "your table is ready" messages, with no paid API. |
| **Queues at the till** | Guests scan a table QR, order from their phone, and pay by QRIS (Midtrans or Xendit, behind one provider interface). |

## Screenshots

| | |
|---|---|
| ![Floor plan](docs/floor.png) **Live floor plan** | ![Order screen](docs/order-screen.png) **HTMX order screen** |
| ![Live margins](docs/margins.png) **Live margins vs target food cost** | ![Loss prevention](docs/loss-prevention.png) **Loss prevention flags** |
| ![Branch KPIs](docs/branch-kpis.png) **Multi-branch KPIs** | ![Menu engineering](docs/menu-engineering.png) **AI menu engineering** |
| ![Campaigns](docs/campaigns.png) **Campaign engine with presets** | ![Promo on a bill](docs/promo-order.png) **Codes and live campaigns on the bill** |
| ![Reservations](docs/reservations.png) **Reservations and waitlist, WhatsApp links** | ![Floor in Indonesian](docs/floor-id.png) **EN · ID language toggle** |
| ![Attendance](docs/attendance-report.png) **Attendance and hours** | <img src="docs/guest-order.png" width="260" alt="Guest QR ordering"> **Guest QR ordering** |

The full feature list is in [docs/features.md](docs/features.md).

## Architecture

```mermaid
flowchart LR
    subgraph Branch["Branch (shop Wi-Fi)"]
        D[Tablets, KDS,<br/>guest phones, printers] --> N[Branch node<br/>FastAPI + SQLite<br/>+ outbox]
    end
    subgraph Cloud
        H[HQ server<br/>FastAPI + PostgreSQL]
        C[Claude API]
        PG[Midtrans / Xendit]
    end
    N -- "push transactions (idempotent)" --> H
    H -- "pull menu, prices, staff" --> N
    H --> C
    H --> PG
```

- **Routers** do HTTP, sessions and role checks. **Services** hold every business rule as plain functions over a DB session, so the same code serves the UI, the AI tools, seeding and sync.
- **Server-rendered** Jinja2 + HTMX, with HTMX and Pico CSS vendored: no JavaScript build step, and the UI works on a LAN with no internet.
- **Money is integer minor units** everywhere, and time is stored in UTC and shown in the branch's zone.

Design details, diagrams and trade-offs: [docs/architecture.md](docs/architecture.md).

## Engineering decisions

- **One writer per row instead of conflict resolution.** HQ owns master data, a branch owns its transactions. A single SQLAlchemy `before_flush` guard enforces it for every route, including ones written later.
- **Transactional outbox.** An `after_flush` hook writes the outbox row in the same transaction as the sale, so a crash can never keep one without the other. HQ applies each row in its own savepoint and parks rows it rejects instead of blocking the queue.
- **Promotions as data, results frozen on the bill.** Campaigns are rows of rules evaluated on every change to an open bill. Each dish is judged by when it was ordered, so a happy-hour price survives a late payment, and a paid bill keeps exactly what it got. Usage limits are counted from bills, not a counter, so offline branches never write HQ-owned rows.
- **Cost snapshots.** Margins are computed from the cost at the moment of sale, so history stays correct when supplier prices change.
- **Explainable flags.** Loss-prevention rules are deliberately simple (minimum events plus a multiple of the team rate), because a flag is a reason to look, not proof.
- **AI is read-only.** The assistant can only call query tools; anything that changes data (repricing, hiding a dish) is a button a manager presses.
- **Gateway-agnostic payments.** Status is confirmed by webhook *or* polling, so QRIS works even on a branch server the internet can't reach.
- **Security basics done properly.** Hashed PINs with exponential lockout, signed sessions, constant-time webhook signature checks, and the app refuses to start in production with the default secret key.

## Tech stack

| Layer | Choice |
|---|---|
| Backend | Python 3.13, FastAPI, SQLModel / SQLAlchemy 2, Alembic |
| Database | PostgreSQL (HQ), SQLite (dev and branch nodes) |
| Frontend | Jinja2, HTMX, Pico CSS, a service worker for the offline page, English / Bahasa Indonesia |
| AI | Anthropic Claude (tool use, Haiku by default) |
| Payments | QRIS via Midtrans or Xendit, plus a mock provider for demos |
| Hardware | ESC/POS thermal printers over TCP 9100 |
| Ops | Docker Compose, Caddy (automatic HTTPS), nightly backups, GitHub Actions, Ruff |

## Quick start

```bash
git clone https://github.com/VinsensiusF/tablesense.git && cd tablesense
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m app.seed --owner-pin 1234 --demo   # 2 branches, 60 days of sales (~1 min)
uvicorn app.main:app --reload
```

Open http://localhost:8000 and log in with PIN **1234** (owner). Other demo PINs: manager 2222, cashier 1111, kitchen 3333. Set `TS_PAYMENT_PROVIDER=mock` to try guest QR ordering with a simulated payment, and `ANTHROPIC_API_KEY` to enable the AI assistant.

Production with Docker:

```bash
cp .env.example .env   # set TS_SECRET_KEY, DB password, domain
docker compose up -d
```

Deployment, branch servers, upgrades and every setting: [docs/deployment.md](docs/deployment.md).

## Testing

```bash
ruff check app tests e2e
pytest -q                     # unit and integration tests

pip install -r requirements-e2e.txt && python -m playwright install chromium
pytest e2e --browser chromium  # end-to-end, in a real browser
```

135 tests cover money and tax maths, order flow, stock deduction, costing, attendance, reports, sync (including idempotent re-push, read-only guards and id translation), migrations, PIN throttling, printing, loss rules, tips, guest ordering, campaign rewards and time windows, promo codes, reservations, WhatsApp links and the language toggle, plus edge cases such as comped bills, double payments, cross-branch permissions, overlapping attendance corrections, refunds (including automatic QRIS refunds through the provider, queued and retried offline) and the one-open-bill-per-table guard.

The end-to-end suite starts a real server on a fresh, migrated database with the demo restaurant and drives it with Playwright: login and PIN errors, a dine-in order through the kitchen screen to a split card/cash payment, manager discount, void and refund, comped bills, promo codes, guest QR ordering paid with (mock) QRIS, reservations with double-booking, the clock station, the language toggle and role permissions. CI runs lint, tests and the browser suite on every push.

## Project structure

```
app/
  routers/     HTTP endpoints by area (pos, inventory, attendance, reports, ai, guest, sync, admin)
  services/    business rules: orders, campaigns, reservations, costing, loss, variance, gratuity, forecast, ai, ...
  templates/   Jinja2 + HTMX pages
  migrations/  Alembic, run automatically on start
  sync.py      branch-node outbox, read-only guard, HQ ingest
  payments.py  QRIS provider interface (mock, Midtrans, Xendit)
  printing.py  ESC/POS receipt and kitchen tickets
  i18n.py      English / Bahasa Indonesia strings
tests/         pytest suite
e2e/           Playwright end-to-end suite
deploy/        Caddyfile; docker-compose files at the root
docs/          architecture, features, deployment, screenshots
```

## Roadmap

Done: POS and kitchen display, inventory and recipes, attendance, finance and multi-branch KPIs, AI insights, offline branch servers, live costing, loss prevention, QR ordering with QRIS, tip distribution, printing, campaigns and promo codes, reservations and waitlist, English / Bahasa Indonesia.

Ideas next: a loyalty / member program (members-only campaigns), online booking page for guests, translated back-office reports.

## License

[MIT](LICENSE) © VinsensiusF

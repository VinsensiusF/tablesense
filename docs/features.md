# Features in detail

[← Back to README](../README.md)

## Sales

| Area | What it does |
|---|---|
| **Floor** | Live table map (free/busy with running total), takeaway and delivery orders |
| **Ordering** | Menu by category, modifiers with price add-ons, notes, and one-tap quantity changes (HTMX, no page reloads) |
| **Kitchen display** | "Send to kitchen" pushes lines to a self-refreshing kitchen board; cooks mark items ready |
| **Payments** | Cash (with change), card, QR/e-wallet, transfer; split a bill across several payments |
| **Refunds** | Managers refund a paid bill with a reason. Each payment is reversed with its own method in today's shift, and the stock it used goes back (or, if the food was made, is booked as waste so the cost moves from COGS to waste). Shown on the receipt, the dashboard and in loss prevention |
| **Automatic QRIS refunds** | QRIS paid online through Midtrans or Xendit goes back to the guest through the same provider, with an idempotency key so a retry can't pay twice. Without internet the refund waits in a queue and is retried every minute (`TS_REFUND_RETRY_SECONDS`). A refused refund (e.g. past the provider's refund window) is flagged on the receipt with *Try again* and *I returned it by hand*. Card payments on a bank EDC terminal can't be automated, so the receipt tells the manager exactly what to void there, plus cash from the drawer and counter-QR to return by transfer |
| **Tax & service** | Configurable tax (e.g. Indonesian PB1 on top, or EU VAT included in prices) and optional service charge |
| **Cash shifts** | Open with a float, see takings by method, and close with a counted-cash variance (over/short) |
| **Receipts** | 80 mm thermal-printer layout, printed from the browser or straight to a network printer |
| **Roles** | Owner, manager, cashier and kitchen with fast PIN login; manager-only discounts, voids and refunds |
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

![Food cost](food-cost.png)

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

![Attendance report](attendance-report.png)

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

![Branch KPIs](branch-kpis.png)

### AI insights (Phase 5)

| Area | What it does | Needs API key? |
|---|---|---|
| **Ask your data** | Chat with Claude about sales, costs, stock and staff ("Why was Tuesday slow?", "Who was late most this month?") | Yes |
| **Daily briefing** | A short morning summary of yesterday vs last week, cost health, low stock, staff issues and what to prep for tomorrow, cached once per day | Yes |
| **Demand forecast** | Expected portions per dish for the next 1–7 days, from the same weekday over the last 4 weeks | No |
| **Smart reorder** | Forecast × recipes − stock on hand = what to buy; one click creates a draft purchase order per supplier | No |
| **Menu engineering** | Stars, plowhorses, puzzles and dogs (Kasavana & Smith) with a concrete action for each | No |

**How the assistant stays safe and accurate:** Claude never touches the database. It can only call seven read-only, pre-aggregated tools (`app/services/ai.py`), which reuse the same code as the dashboards, so every number it quotes is one you can find on a report. Managers' tools are scoped to their own branch. The default model is **Claude Haiku 5.5** (a question costs a fraction of a cent), and the AI page shows this month's call count and estimated cost.

![Menu engineering](menu-engineering.png)

![Order screen](order-screen.png)

### Costing and live margins

| Question | Answer |
|---|---|
| **Is COGS calculated per sale?** | Yes. When a bill is paid, each line stores `unit_cost` (dish plus modifiers at that moment's ingredient cost), and every stock movement stores the unit cost too. Reports read these snapshots, so a later price rise never rewrites last month's margin. |
| **What happens when a supplier raises prices?** | Receiving a purchase order updates the weighted-average cost, records the paid price in a price history, and flashes what moved ("Chicken +84%. 1 dish now over food-cost target: Ayam Bakar Madu"). |
| **How are margins kept current?** | *Inventory → Recipes & margins* shows each dish's average cost (stock on the shelf) and latest cost (last delivery price). A dish is judged on the higher of the two, so a spike shows the day it's received instead of weeks later. |
| **What do I do about it?** | Dishes over target (`TS_TARGET_FOOD_COST_PCT`, default 33%, or a per-dish target) get a suggested price, rounded up to `TS_PRICE_ROUNDING` and including tax if your prices do, plus a one-click button to apply it. Alerts also appear on the dashboard and in the AI briefing. |

![Recipes and margins](margins.png)

### Guest QR ordering and QRIS

Each table gets a QR code (*Tables → Print table QR codes*). Guests scan it, browse the menu on their phone, add modifiers and notes, and send the order. Staff see a 📱 badge on the floor, check the order and tap *Send to kitchen*, or set `TS_QR_AUTO_SEND=true` to skip that step. Guests can then pay the bill with QRIS. Behind it is a small provider interface (`app/payments.py`) with **Midtrans** and **Xendit** implementations plus a **mock** for testing. Payment is confirmed by the gateway's signed webhook *or* by polling its status API, so it also works on a branch server that the internet can't reach. Payments are recorded once, however many times the gateway reports them.

Safeguards: codes are random and can be regenerated per table, a phone can send at most 3 orders a minute and 30 items each, and online payment only appears while a cash shift is open, so every payment lands in a shift.

<img src="guest-order.png" alt="Guest ordering on a phone" width="300">

### Loss prevention, variance, menu actions and tips

| Area | What it does |
|---|---|
| **Loss prevention** (Reports) | Per cashier: voids, discounts, refunds, **items removed after the kitchen had them**, and cash over/short, each compared with the team's rate. Someone is flagged at 3+ events and 2× the team rate, or 2+ short shifts. Every event is logged with who did it and whose bill it was. |
| **Stock variance** (Inventory) | Recipe usage vs what counts found, giving the unexplained loss in kg and rupiah per ingredient, separate from recorded waste. Flagged above 5%. |
| **Menu engineering actions** (AI insights) | Each dish gets a next step with a number on it, such as "Raise to Rp 60.000: +Rp 220.000 profit a month even if 5% fewer are ordered". It also suggests what to promote and what to drop, with one-click apply. |
| **Tips & service charge** (Attendance) | Pool = service charge × staff share + tips. It's split by clocked hours × role weight, in whole rupiah that add up exactly, with CSV export for payroll. |

![Loss prevention](loss-prevention.png)

### Campaigns: happy hour, promo codes, BOGO, combos

*Campaigns* is one engine for every kind of promotion. Each campaign is a set of plain rules:

| Part | Options |
|---|---|
| **When** | weekdays, a time window (can run past midnight, e.g. 22:00–02:00), a start and end date |
| **Where / what** | branches, order types (dine-in, takeaway, delivery), categories, specific dishes; empty means everything |
| **Reward** | % off · amount off (per item, or once per bill) · set price per item · buy X get Y (cheapest free or % off) · bundle ("any 2 for Rp 55.000") · optional cap per bill |
| **Conditions** | minimum spend, a promo code that must be typed in, a limit on total bills |
| **Stacking** | non-stacking campaigns don't combine (the guest gets the best one); stacking ones add on top |

Presets (happy hour, promo code, buy 1 get 1, combo deal, lunch special, takeaway discount) fill the form, and everything stays editable. Campaigns are evaluated on the whole bill every time it changes, and the POS and guest QR menu show what's running with a badge on each dish. Timing is per dish: something ordered at 17:55 keeps the happy-hour price even if the bill is paid at 18:30. A paid bill is frozen, so editing a campaign never rewrites history, and receipts list each promotion by name.

Cashiers type promo codes on the order screen. The checks give a clear reason when a code is refused (expired, used up, minimum spend, wrong branch or order type). Codes count towards that cashier's discounts in loss prevention, and the report's *Campaigns* table shows who uses each code most: one person typing a code on most bills is a classic way to pocket the difference.

![Campaigns](campaigns.png)
![A bill with a promo code and a running campaign](promo-order.png)
![Campaigns on the loss-prevention report](loss-campaigns.png)

### Reservations and waitlist

*Reservations* (next to Floor) has the day's bookings and the walk-in waitlist side by side. Bookings can hold a table; the app refuses a second booking on the same table within 90 minutes, and the floor plan shows a "Reserved 19:30" badge two hours ahead. The waitlist tracks how long each party has waited against what they were quoted, suggests a quote from today's actual average wait, and *Seat* opens the table's bill with the right number of guests.

Guests are messaged with **WhatsApp click-to-chat links** (`wa.me`): *Confirm on WhatsApp* and *Table ready* open WhatsApp with the message already written, in the device's language, and the host presses send. Local numbers like 0812… are converted with `TS_PHONE_COUNTRY_CODE` (62). There's no WhatsApp Business API account, fee or template approval to manage.

![Reservations and waitlist](reservations.png)

### English and Bahasa Indonesia

An **EN · ID** toggle in the header switches the language per device, so the kitchen tablet can run in Indonesian while the owner reads reports in English. Every screen is translated: the till, kitchen, clock-in, reservations, guest QR menu and the whole back office (reports, inventory, attendance, campaigns, staff, AI and sync). A test fails if a template phrase has no Indonesian entry. The English text is the translation key (`app/i18n.py`), so an untranslated string simply shows in English, and adding a language is one dictionary. `TS_LANGUAGE` sets the default.

| | |
|---|---|
| ![Floor in Bahasa Indonesia](floor-id.png) | <img src="guest-id.png" width="260" alt="Guest menu in Bahasa Indonesia"> |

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


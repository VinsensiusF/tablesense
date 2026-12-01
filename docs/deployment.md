# Deployment and configuration

[← Back to README](../README.md)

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

### Upgrades

`git pull && docker compose up -d --build`. Database migrations (Alembic) run automatically on start.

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
| `TS_LANGUAGE` | `en` or `id` (each device can switch) | `en` |
| `TS_PHONE_COUNTRY_CODE` | `62` (for WhatsApp links) | `34` |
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

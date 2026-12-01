from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from environment variables prefixed with TS_ (or a .env file)."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="TS_", extra="ignore")

    database_url: str = "sqlite:///./tablesense.db"
    secret_key: str = "dev-only-change-me"
    https_only: bool = False

    business_name: str = "TableSense Demo"
    timezone: str = "Asia/Jakarta"  # restaurant local time, used for reports, rosters and receipts
    late_grace_minutes: int = 5

    # AI (optional). Without a key, forecasting and menu engineering still work (they run locally);
    # the assistant and daily briefing need a Claude API key.
    anthropic_api_key: str = ""  # TS_ANTHROPIC_API_KEY; falls back to the standard ANTHROPIC_API_KEY
    ai_model: str = "claude-haiku-5-5"  # cheapest current model; set claude-opus-5-5 for deeper analysis
    ai_language: str = "English"  # e.g. "Bahasa Indonesia"

    # UI language default ("en" or "id"); each device can switch with the toggle in the header.
    language: str = "en"
    phone_country_code: str = "62"  # turns local numbers like 0812... into WhatsApp links

    @property
    def ai_key(self) -> str:
        import os

        return self.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")
    # Defaults fit an Indonesian restaurant: IDR, 10% PB1 added on top.
    # Spain example: currency=EUR, currency_decimals=2, tax_rate=0.10, tax_inclusive=true, service_charge_rate=0
    currency: str = "IDR"
    currency_symbol: str = "Rp"
    currency_decimals: int = 0
    thousands_separator: str = "."
    decimal_separator: str = ","
    tax_label: str = "PB1"
    tax_rate: float = 0.10
    tax_inclusive: bool = False
    service_charge_rate: float = 0.0
    # Guest QR ordering: each table's QR opens the menu on the guest's phone.
    qr_ordering: bool = True
    qr_auto_send: bool = False  # False = staff review guest orders before the kitchen gets them
    public_url: str = ""  # base URL printed in table QR codes; defaults to the address you open the app on
    # Online QRIS payment for guests: "" (off), "mock" (test only, never real money), "midtrans" or "xendit".
    payment_provider: str = ""
    midtrans_server_key: str = ""
    midtrans_production: bool = False
    xendit_secret_key: str = ""
    xendit_callback_token: str = ""
    # Refunds of online QRIS payments go back through the provider automatically; ones that
    # couldn't be sent (internet or provider down) are retried this often.
    refund_retry_seconds: int = 60
    # Network thermal printers (ESC/POS), as "host:port", e.g. "192.168.1.50:9100". Empty = browser printing.
    receipt_printer: str = ""
    kitchen_printer: str = ""
    printer_width: int = 48  # characters per line: 48 for 80 mm paper, 32 for 58 mm
    receipt_footer: str = "Terima kasih! Thank you!"
    # Deployment role. "hq": the central server (also fine for a single-site setup).
    # "node": a branch's on-site server that keeps selling during internet outages and
    # syncs with HQ. A node needs hq_url and the node_token generated on HQ's Staff page.
    mode: str = "hq"
    hq_url: str = ""
    node_token: str = ""
    sync_interval_seconds: int = 30
    # Service charge and tips shared with staff by hours worked. Share < 1 keeps part of the
    # service charge for the house (e.g. 0.9 = 10% kept for breakage/training).
    service_charge_staff_share: float = 1.0
    # Points per hour by role; a role left out (or 0) gets nothing. Owners never take a share.
    tip_weights: str = "manager=1.5,cashier=1,kitchen=1"
    # Loss prevention: a closed drawer more than this far short (minor units) counts as a short shift.
    cash_variance_tolerance: int = 20000
    # Margin alerts: a dish is flagged when its ingredient cost exceeds this % of its net price.
    target_food_cost_pct: float = 33.0
    # Suggested prices round up to this step, in minor units (IDR 500; use 10 for EUR 0.10).
    price_rounding: int = 500


settings = Settings()

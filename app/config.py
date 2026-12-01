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
    # Margin alerts: a dish is flagged when its ingredient cost exceeds this % of its net price.
    target_food_cost_pct: float = 33.0
    # Suggested prices round up to this step, in minor units (IDR 500; use 10 for EUR 0.10).
    price_rounding: int = 500


settings = Settings()

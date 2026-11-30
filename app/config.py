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


settings = Settings()

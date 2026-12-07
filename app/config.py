from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://querymind_ro:querymind_ro_pw@localhost:5432/shop"
    gemini_api_key: str | None = None
    llm_model: str = "gemini-3.5-flash-lite"
    llm_timeout_s: float = 60.0

    max_rows: int = 200
    statement_timeout_ms: int = 3000
    max_retries: int = 2
    max_question_chars: int = 500

    # Tables the model may see and query. Anything else (e.g. admin_users) is invisible.
    allowed_tables: list[str] = ["customers", "products", "orders", "order_items"]
    # Columns hidden from the model and rejected by the validator (PII).
    denied_columns: list[str] = ["customers.email", "customers.phone"]


@lru_cache
def get_settings() -> Settings:
    return Settings()

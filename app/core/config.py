import logging
from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str
    test_database_url: str | None = None
    environment: str = "development"
    log_level: str = "INFO"
    sql_echo: bool = False
    db_pool_recycle_seconds: int = 1800
    db_connect_timeout_seconds: int = 5
    app_password: str = ""
    session_secret: str = "dev-insecure-change-me"
    session_cookie_name: str = "notification_session"
    session_max_age: int = 60 * 60 * 24 * 30
    api_jwt_secret: str = "dev-insecure-api-secret-change-me"
    api_token_ttl_seconds: int = 60 * 60
    cors_allowed_origins: str = ""
    scrape_interval_seconds: int = 60 * 60 * 3
    scrape_active_start_hour: int = 6
    scrape_active_end_hour: int = 21
    product_scrape_interval_seconds: int = 60 * 60 * 24
    scraper_user_agent: str = "notification-service/0.1"
    scraper_impersonate: str = "chrome"
    scraper_html_user_agent: str | None = None
    scraper_proxy_url: str | None = None
    scraper_html_proxy_url: str | None = None
    scraper_timeout_seconds: float = 15.0
    job_reshow_after_seconds: int = 60 * 30
    job_recency_days: int = 30
    notification_interval_seconds: int = 60 * 60
    redis_url: str | None = None
    redis_key_prefix: str = "notification"
    redis_socket_timeout_seconds: float = 2.0
    scrape_lock_ttl_seconds: int = 60
    scrape_lock_renew_interval_seconds: float | None = None
    scrape_lock_wait_timeout_seconds: float | None = None

    @field_validator("scrape_active_start_hour", "scrape_active_end_hour")
    @classmethod
    def _validate_hour(cls, value: int) -> int:
        if not 0 <= value <= 23:
            raise ValueError("must be between 0 and 23")
        return value

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in logging.getLevelNamesMapping():
            raise ValueError(f"unknown log level: {value!r}")
        return normalized

    @model_validator(mode="after")
    def _validate_scrape_schedule(self) -> "Settings":
        if self.scrape_interval_seconds < 0:
            raise ValueError("SCRAPE_INTERVAL_SECONDS must be >= 0")
        if self.product_scrape_interval_seconds < 0:
            raise ValueError("PRODUCT_SCRAPE_INTERVAL_SECONDS must be >= 0")
        if self.notification_interval_seconds < 0:
            raise ValueError("NOTIFICATION_INTERVAL_SECONDS must be >= 0")
        if self.api_token_ttl_seconds <= 0:
            raise ValueError("API_TOKEN_TTL_SECONDS must be > 0")
        if self.db_connect_timeout_seconds <= 0:
            raise ValueError("DB_CONNECT_TIMEOUT_SECONDS must be > 0")
        if self.scrape_active_start_hour > self.scrape_active_end_hour:
            raise ValueError(
                "SCRAPE_ACTIVE_START_HOUR must be <= SCRAPE_ACTIVE_END_HOUR"
            )
        if self.scrape_lock_ttl_seconds <= 0:
            raise ValueError("SCRAPE_LOCK_TTL_SECONDS must be > 0")
        wait = self.scrape_lock_wait_timeout_seconds
        if wait is not None and wait < 0:
            raise ValueError("SCRAPE_LOCK_WAIT_TIMEOUT_SECONDS must be >= 0")
        renew = self.scrape_lock_renew_interval_seconds
        if renew is not None and not 0 < renew < self.scrape_lock_ttl_seconds:
            raise ValueError(
                "SCRAPE_LOCK_RENEW_INTERVAL_SECONDS must be between 0 and "
                "SCRAPE_LOCK_TTL_SECONDS"
            )
        return self

    @property
    def effective_scrape_lock_renew_interval(self) -> float:
        if self.scrape_lock_renew_interval_seconds is not None:
            return self.scrape_lock_renew_interval_seconds
        return self.scrape_lock_ttl_seconds / 3

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_allowed_origins.split(",")
            if origin.strip()
        ]

    @property
    def normalized_database_url(self) -> str:
        url = self.database_url
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+psycopg://", 1)
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url


@lru_cache
def get_settings() -> Settings:
    settings = Settings.model_validate({})
    if settings.is_production:
        if not settings.app_password:
            raise RuntimeError("APP_PASSWORD must be set in production")
        if settings.session_secret == "dev-insecure-change-me":
            raise RuntimeError("SESSION_SECRET must be changed in production")
        if settings.api_jwt_secret == "dev-insecure-api-secret-change-me":
            raise RuntimeError("API_JWT_SECRET must be changed in production")
    return settings

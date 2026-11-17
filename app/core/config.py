from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Ye params URL me Neon deta hai, par asyncpg inhe seedha nahi samajhta.
# Inhe URL se hata ke SSL ko connect_args se pass karenge.
_DRIVER_ONLY_PARAMS = {"sslmode", "channel_binding"}


def _change_scheme(url: str, scheme: str) -> str:
    """postgresql://... ko postgresql+asyncpg://... jaisa banata hai."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(scheme=scheme))


def _strip_params(url: str, drop: set[str]) -> str:
    """URL ki query string se given params hata deta hai."""
    parts = urlsplit(url)
    kept = [(k, v) for k, v in parse_qsl(parts.query) if k not in drop]
    return urlunsplit(parts._replace(query=urlencode(kept)))


class Settings(BaseSettings):
    # .env kahan se padhna hai, aur extra variables ignore karne hain
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---------- App info ----------
    PROJECT_NAME: str = "Chhaon"  # final naam yahan daal de
    VERSION: str = "0.1.0"
    API_V1_PREFIX: str = "/api/v1"
    ENVIRONMENT: Literal["dev", "test", "prod"] = "dev"
    LOG_LEVEL: str = "INFO"

    # ---------- Database (required, default nahi) ----------
    DATABASE_URL: str          # pooled, app ke liye
    DATABASE_URL_DIRECT: str   # direct, Alembic migrations ke liye

    # ---------- Redis ----------
    REDIS_URL: str = "redis://localhost:6379/0"

    # ---------- Security (SECRET_KEY ka default NAHI rakhna) ----------
    SECRET_KEY: str = Field(min_length=32)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ---------- External APIs (weather module ke time bharna) ----------
    WEATHER_API_KEY: str | None = None
    WEATHER_API_BASE_URL: str | None = None

    # ---------- CORS (frontend ke allowed origins) ----------
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:5173"]

    # ---------- Derived properties ----------
    @property
    def is_prod(self) -> bool:
        return self.ENVIRONMENT == "prod"

    @property
    def async_database_url(self) -> str:
        """App ke liye: postgresql+asyncpg://, bina sslmode/channel_binding ke."""
        url = _strip_params(self.DATABASE_URL, _DRIVER_ONLY_PARAMS)
        return _change_scheme(url, "postgresql+asyncpg")

    @property
    def sync_database_url(self) -> str:
        """Alembic ke liye: direct URL, psycopg2 driver (ye sslmode samajhta hai)."""
        return _change_scheme(self.DATABASE_URL_DIRECT, "postgresql+psycopg2")

    @property
    def db_connect_args(self) -> dict:
        """asyncpg ke liye SSL. Local docker DB (bina ssl) pe khaali dict."""
        query = dict(parse_qsl(urlsplit(self.DATABASE_URL).query))
        if query.get("sslmode") in {"require", "verify-ca", "verify-full"}:
            return {"ssl": "require"}
        return {}


@lru_cache
def get_settings() -> Settings:
    """Cache isliye ki har import pe .env dobara na padhna pade."""
    return Settings()


settings = get_settings()
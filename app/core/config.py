from functools import lru_cache
from math import isclose
from pathlib import Path
from string import hexdigits
from typing import Literal
from urllib.parse import urlsplit

from pydantic import (
    AliasChoices,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

ROOT = Path(__file__).resolve().parents[2]


def postgres_url(value: SecretStr) -> URL:
    try:
        url = make_url(value.get_secret_value())
        if (
            url.drivername in {"postgres", "postgresql", "postgresql+asyncpg"}
            and url.host
            and url.username
            and url.password
            and url.database
            and set(url.query) <= {"sslmode", "channel_binding"}
            and url.query.get("sslmode", "verify-full")
            in {"require", "verify-ca", "verify-full", "disable"}
            and url.query.get("channel_binding", "prefer") in {"require", "prefer", "disable"}
            and (
                url.query.get("sslmode") != "disable"
                or url.host in {"localhost", "127.0.0.1", "::1", "postgis"}
            )
        ):
            return url
    except (ArgumentError, ValueError):
        # URL parser exceptions can contain the original input.
        pass
    raise ValueError(
        "Expected a supported PostgreSQL URL with credentials and verified TLS for remote hosts."
    )


def is_pooled(url: URL) -> bool:
    return "-pooler" in (url.host or "").split(".")[0].lower()


def endpoint_host(url: URL) -> str:
    return (url.host or "").lower().rstrip(".").replace("-pooler.", ".")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    PROJECT_NAME: str = "EcoNav AI"
    SERVICE_NAME: str = "econav-api"
    VERSION: str = "0.1.0"
    API_V1_PREFIX: str = Field(default="/api/v1", pattern=r"^/api/v[1-9][0-9]*$")
    ENVIRONMENT: Literal["development", "testing", "staging", "production"] = "development"
    JWT_SECRET_KEY: SecretStr | None = None
    JWT_ISSUER: str = Field(default="econav-api", min_length=1, max_length=128)
    JWT_AUDIENCE: str = Field(default="econav-mobile", min_length=1, max_length=128)
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15, ge=1, le=30)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=30, ge=1, le=90)
    ECONAV_DEBUG: bool = False
    API_DOCS_ENABLED: bool | None = None
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    DATABASE_URL: SecretStr
    DATABASE_URL_DIRECT: SecretStr | None = None
    MIGRATION_DATABASE_URL: SecretStr | None = None
    DB_CONNECT_TIMEOUT: float = Field(default=5, gt=0, le=60)
    DB_READINESS_TIMEOUT: float = Field(default=8, gt=0, le=60)
    DB_POOL_SIZE: int = Field(default=5, ge=1)
    DB_MAX_OVERFLOW: int = Field(default=5, ge=0)
    DB_POOL_TIMEOUT: float = Field(default=5, gt=0, le=60)
    DB_POOL_RECYCLE: int = Field(default=300, gt=0)
    REDIS_URL: SecretStr | None = None
    EMAIL_BACKEND: Literal["disabled", "mailpit", "smtp"] = "disabled"
    EMAIL_HOST: str | None = None
    EMAIL_PORT: int = Field(default=1025, ge=1, le=65535)
    EMAIL_USERNAME: str | None = None
    EMAIL_PASSWORD: SecretStr | None = None
    EMAIL_FROM: str = "EcoNav AI <noreply@localhost>"
    EMAIL_USE_TLS: bool = False
    ACCOUNT_LINK_BASE_URL: str = "http://localhost:3000/account"
    REDIS_CONNECT_TIMEOUT: float = Field(default=2, gt=0, le=10)
    REDIS_RATE_LIMIT_PREFIX: str = Field(default="econav:rl", min_length=1, max_length=48)
    NAVIGATION_REDIS_PREFIX: str = Field(default="econav:navigation", min_length=1, max_length=48)
    NAVIGATION_SESSION_IDLE_SECONDS: int = Field(default=1800, ge=60, le=86400)
    NAVIGATION_SESSION_MAX_LIFETIME_SECONDS: int = Field(default=14400, ge=3600, le=86400)
    NAVIGATION_SESSION_CAPACITY: int = Field(default=256, ge=1, le=10000)
    GEOSPATIAL_ENABLED: bool = True
    OSM_OVERPASS_INSTANCE: Literal["main", "coffee", "asia"] = "main"
    OSM_REQUEST_TIMEOUT_SECONDS: int = Field(default=35, ge=5, le=60)
    OSM_USER_AGENT: str = Field(
        default="EcoNav-AI/0.1 academic pedestrian GIS study",
        min_length=12,
        max_length=160,
        pattern=r"^[ -~]+$",
    )
    GEOSPATIAL_MAX_STUDY_AREA_KM2: float = Field(default=3, gt=0, le=8)
    GEOSPATIAL_MAX_VIEWPORT_AREA_KM2: float = Field(default=3, gt=0, le=8)
    GEOSPATIAL_MAX_FEATURE_RESULTS: int = Field(default=100, ge=50, le=250)
    GEOSPATIAL_MAX_SNAP_DISTANCE_METERS: int = Field(default=150, ge=50, le=500)
    GEOSPATIAL_CACHE_DIRECTORY: Path = ROOT / "data" / "raw" / "osm-cache"
    ML_ENABLED: bool = True
    ML_MODEL_DIRECTORY: Path = ROOT / "data" / "models"
    ML_MAX_INFERENCE_BATCH_SIZE: int = Field(default=10, ge=1, le=10)
    ML_DEFAULT_INTERVAL_COVERAGE: float = Field(default=0.9, ge=0.8, le=0.95)
    ROUTING_ENABLED: bool = True
    ROUTING_MAX_SNAP_DISTANCE_METERS: int = Field(default=100, ge=5, le=150)
    ROUTING_MAX_JOURNEY_METERS: int = Field(default=5000, ge=100, le=10000)
    ROUTING_MAX_CANDIDATES: int = Field(default=8, ge=1, le=20)
    ROUTING_SEARCH_TIMEOUT_SECONDS: float = Field(default=3, gt=0, le=10)
    ROUTING_MAX_CONCURRENT_SEARCHES: int = Field(default=4, ge=1, le=8)
    ROUTING_GRAPH_CACHE_MAX_ENTRIES: int = Field(default=3, ge=1, le=5)
    PURA_ENABLED: bool = True
    PURA_ALGORITHM_VERSION: Literal["pura-v1"] = "pura-v1"
    PURA_MAX_SEARCH_SECONDS: int = Field(default=10, ge=1, le=20)
    PURA_MAX_LABELS_PER_STATE: int = Field(default=50, ge=2, le=100)
    PURA_MAX_TOTAL_LABELS: int = Field(default=100000, ge=1000, le=150000)
    PURA_TIME_STEP_SECONDS: int = Field(default=60, ge=30, le=300)
    PURA_MAX_DEPARTURE_CANDIDATES: int = Field(default=12, ge=1, le=12)
    NAVIGATION_OFF_ROUTE_DISTANCE_METERS: float = Field(default=30, ge=10, le=100)
    NAVIGATION_OFF_ROUTE_CONFIRMATIONS: int = Field(default=3, ge=2, le=6)
    NAVIGATION_OFF_ROUTE_MIN_SECONDS: int = Field(default=10, ge=1, le=60)
    NAVIGATION_REROUTE_COOLDOWN_SECONDS: int = Field(default=30, ge=5, le=300)
    NAVIGATION_FORECAST_REFRESH_SECONDS: int = Field(default=600, ge=60, le=3600)
    NAVIGATION_EXPOSURE_MAX_GAP_SECONDS: int = Field(default=30, ge=5, le=120)
    NAVIGATION_ENV_MIN_IMPROVEMENT_PERCENT: float = Field(default=5, ge=0, le=50)
    NAVIGATION_ENV_MAX_EXTRA_TIME_PERCENT: float = Field(default=15, ge=0, le=100)
    RISK_ENGINE_ENABLED: bool = True
    RISK_ALGORITHM_VERSION: Literal["ehes-baseline-v1"] = "ehes-baseline-v1"
    RISK_THERMAL_WEIGHT: float = Field(default=0.60, ge=0, le=1)
    RISK_SOLAR_WEIGHT: float = Field(default=0.25, ge=0, le=1)
    RISK_GEOGRAPHY_WEIGHT: float = Field(default=0.15, ge=0, le=1)
    RISK_DEFAULT_GRID_SIZE_METERS: int = 100
    RISK_MAX_GRID_CELLS: int = Field(default=5000, ge=1, le=5000)
    RISK_MAX_FEATURE_RESULTS: int = Field(default=100, ge=25, le=250)
    RISK_MAX_SNAPSHOT_AGE_SECONDS: int = Field(default=3600, ge=900, le=21600)
    OPEN_METEO_ENABLED: bool = True
    OPENAQ_ENABLED: bool = False
    OPENAQ_API_KEY: SecretStr | None = None
    ENVIRONMENT_REQUEST_TIMEOUT_SECONDS: float = Field(default=30, gt=0, le=45)
    ENVIRONMENT_MAX_RETRIES: int = Field(default=2, ge=0, le=3)
    ENVIRONMENT_MAX_CONCURRENT_REQUESTS: int = Field(default=5, ge=1, le=8)
    ENVIRONMENT_CACHE_SIZE: int = Field(default=128, ge=1, le=512)
    ENVIRONMENT_REDIS_CACHE_CAPACITY: int = Field(default=512, ge=32, le=10000)
    ENVIRONMENT_MAX_STALE_SECONDS: int = Field(default=3600, ge=0, le=86400)
    WEATHER_CACHE_TTL_SECONDS: int = Field(default=600, ge=1, le=86400)
    WEATHER_FORECAST_CACHE_TTL_SECONDS: int = Field(default=1800, ge=1, le=86400)
    AIR_QUALITY_CACHE_TTL_SECONDS: int = Field(default=1800, ge=1, le=86400)
    STATION_CACHE_TTL_SECONDS: int = Field(default=86400, ge=1, le=604800)
    HTTP_TIMEOUT: float = Field(default=10, gt=0, le=120)
    CORS_ORIGINS: list[str] = Field(
        default_factory=list, validation_alias=AliasChoices("CORS_ORIGINS", "CORS_ALLOWED_ORIGINS")
    )
    TRUSTED_HOSTS: list[str] = Field(default_factory=list)
    MAX_REQUEST_BODY_BYTES: int = Field(default=1_048_576, ge=1024, le=4_194_304)
    METRICS_ENABLED: bool = True

    @field_validator("RISK_DEFAULT_GRID_SIZE_METERS")
    @classmethod
    def risk_grid_size(cls, size: int) -> int:
        if size not in {50, 100, 250}:
            raise ValueError("Grid spacing must be 50, 100 or 250 metres.")
        return size

    @model_validator(mode="after")
    def risk_weights_total(self):
        if not isclose(
            self.RISK_THERMAL_WEIGHT + self.RISK_SOLAR_WEIGHT + self.RISK_GEOGRAPHY_WEIGHT,
            1,
            abs_tol=1e-9,
        ):
            raise ValueError("Risk component weights must sum to one.")
        return self

    @model_validator(mode="after")
    def production_dependencies(self):
        if self.ENVIRONMENT == "production" and self.REDIS_URL is None:
            raise ValueError("REDIS_URL is required in production for shared rate limits.")
        if self.ENVIRONMENT == "production" and self.REDIS_URL is not None:
            if urlsplit(self.REDIS_URL.get_secret_value()).scheme != "rediss":
                raise ValueError("Production REDIS_URL must use TLS (rediss://).")
        if self.ENVIRONMENT == "production" and self.TRUSTED_HOSTS == []:
            raise ValueError("TRUSTED_HOSTS must be configured in production.")
        if self.ENVIRONMENT == "production" and (
            self.EMAIL_BACKEND != "smtp"
            or not self.EMAIL_HOST
            or not self.EMAIL_USE_TLS
            or not self.ACCOUNT_LINK_BASE_URL.startswith("https://")
        ):
            raise ValueError("Production account email requires TLS SMTP and an HTTPS account URL.")
        if self.EMAIL_BACKEND == "mailpit" and self.ENVIRONMENT == "production":
            raise ValueError("Mailpit is forbidden in production.")
        if self.EMAIL_BACKEND == "smtp" and not self.EMAIL_HOST:
            raise ValueError("EMAIL_HOST is required for SMTP delivery.")
        if (
            self.ENVIRONMENT == "production"
            and postgres_url(self.DATABASE_URL).query.get("sslmode", "verify-full") == "disable"
        ):
            raise ValueError("Production PostgreSQL must use TLS.")
        return self

    @field_validator("ENVIRONMENT", mode="before")
    @classmethod
    def normalize_environment(cls, value: str) -> str:
        return {"dev": "development", "test": "testing", "prod": "production"}.get(value, value)

    @field_validator("DATABASE_URL", "DATABASE_URL_DIRECT", "MIGRATION_DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            postgres_url(value)
        return value

    @field_validator("REDIS_URL")
    @classmethod
    def validate_redis_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return value
        try:
            parts = urlsplit(value.get_secret_value())
            local = parts.hostname in {"localhost", "127.0.0.1", "::1", "redis"}
            if (
                parts.scheme not in {"redis", "rediss"}
                or not parts.hostname
                or (parts.scheme != "rediss" and not local)
            ):
                raise ValueError
        except ValueError:
            raise ValueError(
                "Redis must use rediss remotely; redis:// is allowed only locally."
            ) from None
        return value

    @field_validator("CORS_ORIGINS")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parts = urlsplit(origin)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.username is not None
                or "*" in parts.netloc
                or origin != f"{parts.scheme}://{parts.netloc}"
                or parts.port == 0
            ):
                raise ValueError("CORS origins must be explicit HTTP(S) origins.")
        return origins

    def jwt_key(self) -> bytes:
        value = self.JWT_SECRET_KEY.get_secret_value() if self.JWT_SECRET_KEY else ""
        if len(value) == 64 and all(char in hexdigits for char in value):
            key = bytes.fromhex(value)
            if len(set(key)) >= 16:
                return key
        raise RuntimeError("Set JWT_SECRET_KEY to a securely generated 32-byte hexadecimal key.")

    def isolated_database_url(self) -> URL:
        if self.MIGRATION_DATABASE_URL is None:
            raise RuntimeError(
                "Set MIGRATION_DATABASE_URL to a separate direct non-production endpoint."
            )
        target = postgres_url(self.MIGRATION_DATABASE_URL)
        protected = {
            endpoint_host(postgres_url(value))
            for value in (self.DATABASE_URL, self.DATABASE_URL_DIRECT)
            if value is not None
        }
        if is_pooled(target) or endpoint_host(target) in protected:
            raise RuntimeError(
                "MIGRATION_DATABASE_URL must use a separate direct non-production endpoint."
            )
        return target

    def runtime_database_url(self) -> URL:
        if self.ENVIRONMENT == "production":
            return postgres_url(self.DATABASE_URL)
        return self.isolated_database_url()

    def migration_database_url(self) -> URL:
        if self.ENVIRONMENT not in {"development", "testing"}:
            raise RuntimeError("Online Alembic requires development or testing.")
        return self.isolated_database_url()

    @property
    def docs_enabled(self) -> bool:
        if self.API_DOCS_ENABLED is not None:
            return self.API_DOCS_ENABLED
        return self.ENVIRONMENT in {"development", "testing"}


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        fields = ", ".join(sorted({str(item["loc"][0]) for item in exc.errors()}))
        raise RuntimeError(f"Invalid application settings in: {fields}") from None
    except SettingsError:
        raise RuntimeError(
            "Unable to parse application settings. Check environment variable formats."
        ) from None

"""All configuration comes from environment variables (see .env.example).

Nothing secret is hard-coded. In production the app refuses to start with
development-only settings (SQLite, local-disk file storage, a weak JWT secret),
so a misconfigured deploy fails loudly in the logs instead of silently losing data.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()  # reads a local .env during development; on the host, real env vars win


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _str(name: str, default: str = "") -> str:
    """Blank values (e.g. copied straight from .env.example) count as 'not set'."""
    raw = os.getenv(name)
    return default if raw is None or raw.strip() == "" else raw.strip()


def _int(name: str, default: int) -> int:
    return int(_str(name, str(default)))


def normalize_supabase_url(url: str) -> str:
    """Keep only scheme://host. People often paste the Data API URL (https://x.supabase.co/rest/v1/),
    which would send storage calls to PostgREST ('Invalid path specified in request URL')."""
    from urllib.parse import urlsplit

    if not url:
        return ""
    parts = urlsplit(url if "://" in url else f"https://{url}")
    return f"{parts.scheme}://{parts.netloc}"


def normalize_database_url(url: str) -> str:
    """Hosted providers hand out postgres:// URLs; SQLAlchemy + psycopg 3 wants postgresql+psycopg://."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    app_env: str
    database_url: str
    jwt_secret: str
    session_hours: int
    cookie_secure: bool
    storage_backend: str
    supabase_url: str
    supabase_service_key: str
    supabase_bucket: str
    local_storage_dir: str
    max_upload_mb: int
    extraction_timeout_seconds: float
    ocr_enabled: bool
    seed_user_password: str
    log_level: str

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


def load_settings() -> Settings:
    app_env = _str("APP_ENV", "development").lower()
    settings = Settings(
        app_env=app_env,
        database_url=normalize_database_url(_str("DATABASE_URL")),
        jwt_secret=_str("JWT_SECRET"),
        session_hours=_int("SESSION_HOURS", 8),
        cookie_secure=_bool("COOKIE_SECURE", app_env == "production"),
        storage_backend=_str("STORAGE_BACKEND", "supabase").lower(),
        supabase_url=normalize_supabase_url(_str("SUPABASE_URL")),
        supabase_service_key=_str("SUPABASE_SERVICE_KEY"),
        supabase_bucket=_str("SUPABASE_BUCKET", "po-pdfs"),
        local_storage_dir=_str("LOCAL_STORAGE_DIR", ".local_storage"),
        max_upload_mb=_int("MAX_UPLOAD_MB", 5),
        extraction_timeout_seconds=float(_str("EXTRACTION_TIMEOUT_SECONDS", "25")),
        ocr_enabled=_bool("OCR_ENABLED", True),
        seed_user_password=_str("SEED_USER_PASSWORD"),
        log_level=_str("LOG_LEVEL", "INFO").upper(),
    )
    validate(settings)
    return settings


def validate(s: Settings) -> None:
    problems = []
    if not s.database_url:
        problems.append("DATABASE_URL is not set")
    if len(s.jwt_secret) < 32:
        problems.append("JWT_SECRET must be set and at least 32 characters long")
    if s.storage_backend not in {"supabase", "local"}:
        problems.append("STORAGE_BACKEND must be 'supabase' or 'local'")
    if s.storage_backend == "supabase" and not (s.supabase_url and s.supabase_service_key):
        problems.append("STORAGE_BACKEND=supabase needs SUPABASE_URL and SUPABASE_SERVICE_KEY")
    if s.is_production:
        if s.is_sqlite:
            problems.append("SQLite is for local development only; use a hosted Postgres in production")
        if s.storage_backend == "local":
            problems.append("Local-disk storage is for development only; use object storage in production")
    if problems:
        raise ConfigError("; ".join(problems))


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings_cache() -> None:
    """Used by tests that change env vars."""
    global _settings
    _settings = None

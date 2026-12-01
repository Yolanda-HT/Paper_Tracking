from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SKILL_REF_DIR = BASE_DIR / ".agents" / "skills" / "paper-synthesis" / "references"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PaperTrack — Research Paper Hub"
    app_secret_key: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    admin_email: str = "admin@papertrack.local"
    admin_password: str = "papertrack-dev-admin"
    admin_name: str = "Admin"

    database_url: str = ""

    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_figures_bucket: str = "paper-figures"

    cookie_secure: bool = False
    session_max_age_seconds: int = 60 * 60 * 24 * 30  # 30 days
    max_pdf_bytes: int = 40 * 1024 * 1024  # 40 MB

    @property
    def effective_database_url(self) -> str:
        raw = (self.database_url or "").strip()
        if not raw:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{DATA_DIR / 'paper_tracker.db'}"
        if raw.startswith("postgres://"):
            return raw.replace("postgres://", "postgresql+psycopg://", 1)
        if raw.startswith("postgresql://") and "+psycopg" not in raw:
            return raw.replace("postgresql://", "postgresql+psycopg://", 1)
        return raw

    @property
    def effective_secret_key(self) -> str:
        if self.app_secret_key.strip():
            return self.app_secret_key.strip()
        # Persist a local dev secret in data/.dev_secret so sessions survive restarts locally
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        secret_file = DATA_DIR / ".dev_secret"
        if secret_file.exists():
            return secret_file.read_text(encoding="utf-8").strip()
        generated = secrets.token_urlsafe(48)
        secret_file.write_text(generated, encoding="utf-8")
        return generated

    @property
    def use_supabase_storage(self) -> bool:
        return bool(self.supabase_url.strip() and self.supabase_service_role_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()

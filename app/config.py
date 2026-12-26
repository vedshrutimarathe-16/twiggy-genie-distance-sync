"""Environment-driven application configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATASET_URL = (
    "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
)
DEFAULT_DATASET_SHA256 = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"

DOUBLE_CONFIRM_THRESHOLD_PAISE = 200_000  # ₹2,000.00
DELIVERY_FEE_PAISE = 3_000  # ₹30.00 synthetic delivery fee
GST_RATE_BPS = 500  # 5% GST in basis points


def _parse_origins(raw: str) -> tuple[str, ...]:
    items = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    return tuple(items)


@dataclass(frozen=True)
class Settings:
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "development"))
    app_host: str = field(default_factory=lambda: os.getenv("APP_HOST", "127.0.0.1"))
    app_port: int = field(default_factory=lambda: int(os.getenv("APP_PORT", "8000")))
    database_path: Path = field(
        default_factory=lambda: Path(os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "twiggy.db")))
    )
    dataset_url: str = field(default_factory=lambda: os.getenv("DATASET_URL", DEFAULT_DATASET_URL))
    dataset_sha256: str = field(
        default_factory=lambda: os.getenv("DATASET_SHA256", DEFAULT_DATASET_SHA256).strip().lower()
    )
    dataset_dir: Path = field(
        default_factory=lambda: Path(os.getenv("DATASET_DIR", str(BASE_DIR / "data" / "dataset")))
    )
    allowed_origins: tuple[str, ...] = field(
        default_factory=lambda: _parse_origins(
            os.getenv("ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000")
        )
    )
    session_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("SESSION_TTL_SECONDS", "604800"))
    )
    confirmation_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
    )
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "fake").lower())
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", "").strip())
    openrouter_model: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_MODEL", "openrouter/free").strip()
    )
    openrouter_base_url: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
    )
    openrouter_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "30"))
    )
    openrouter_max_retries: int = field(
        default_factory=lambda: int(os.getenv("OPENROUTER_MAX_RETRIES", "2"))
    )
    fixed_now_iso: str = field(default_factory=lambda: os.getenv("FIXED_NOW_ISO", "").strip())

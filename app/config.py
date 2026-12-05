from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = PROJECT_ROOT / "data" / "docs"
INDEX_DIR = PROJECT_ROOT / "data" / "index"


def is_vercel() -> bool:
    return os.getenv("VERCEL", "").strip().lower() in {"1", "true", "yes"}


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    database_url: str
    gemini_api_key: str
    chat_model: str
    embed_model: str
    min_score: float
    input_price_per_m: float
    output_price_per_m: float
    admin_api_key: str
    wa_provider: str
    fonnte_token: str
    meta_wa_token: str
    meta_phone_number_id: str
    meta_verify_token: str


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", ""),
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        chat_model=os.getenv("CHAT_MODEL", "gemini-2.5-flash"),
        embed_model=os.getenv("EMBED_MODEL", "gemini-embedding-001"),
        min_score=_get_float("MIN_SCORE", 0.55),
        input_price_per_m=_get_float("INPUT_PRICE_PER_M", 0.15),
        output_price_per_m=_get_float("OUTPUT_PRICE_PER_M", 0.60),
        admin_api_key=os.getenv("ADMIN_API_KEY", ""),
        wa_provider=os.getenv("WA_PROVIDER", "fonnte").strip().lower(),
        fonnte_token=os.getenv("FONNTE_TOKEN", ""),
        meta_wa_token=os.getenv("META_WA_TOKEN", ""),
        meta_phone_number_id=os.getenv("META_PHONE_NUMBER_ID", ""),
        meta_verify_token=os.getenv("META_VERIFY_TOKEN", ""),
    )


"""Load environment variables and expose typed config."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")


def _required(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise RuntimeError(
            f"Missing required env var: {key}. Copy .env.example to .env and fill it in."
        )
    return val


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    telegram_chat_id: int               # owner — full access (read + write)
    telegram_guest_ids: tuple[int, ...]  # read-only allowed users
    gemini_api_key: str
    gemini_model: str           # primary model (kept for backward-compat)
    gemini_models: list[str]    # fallback chain in priority order

    kis_app_key: str | None
    kis_app_secret: str | None
    kis_account_no: str | None
    kis_env: str               # "real" | "mock"

    upbit_access_key: str | None
    upbit_secret_key: str | None

    dart_api_key: str | None

    google_sheets_credentials_path: str | None
    spreadsheet_id: str | None

    chart_dir: Path
    data_dir: Path


def load() -> Config:
    primary = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    # Comma-separated fallback chain; primary stays at the front.
    chain_env = os.getenv("GEMINI_MODELS")
    if chain_env:
        models = [m.strip() for m in chain_env.split(",") if m.strip()]
    else:
        models = [primary, "gemini-2.5-flash-lite"]
    # Ensure primary is the first element and de-duplicate while preserving order.
    seen: set[str] = set()
    ordered: list[str] = []
    for m in [primary, *models]:
        if m and m not in seen:
            ordered.append(m)
            seen.add(m)

    guest_str = os.getenv("TELEGRAM_GUEST_IDS", "")
    guest_ids = tuple(
        int(x.strip()) for x in guest_str.split(",") if x.strip()
    )

    return Config(
        telegram_bot_token=_required("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=int(_required("TELEGRAM_CHAT_ID")),
        telegram_guest_ids=guest_ids,
        gemini_api_key=_required("GEMINI_API_KEY"),
        gemini_model=primary,
        gemini_models=ordered,
        kis_app_key=os.getenv("KIS_APP_KEY") or None,
        kis_app_secret=os.getenv("KIS_APP_SECRET") or None,
        kis_account_no=os.getenv("KIS_ACCOUNT_NO") or None,
        kis_env=(os.getenv("KIS_ENV") or "real").lower(),
        upbit_access_key=os.getenv("UPBIT_ACCESS_KEY") or None,
        upbit_secret_key=os.getenv("UPBIT_SECRET_KEY") or None,
        dart_api_key=os.getenv("DART_API_KEY") or None,
        google_sheets_credentials_path=os.getenv("GOOGLE_SHEETS_CREDENTIALS_PATH") or None,
        spreadsheet_id=os.getenv("SPREADSHEET_ID") or None,
        chart_dir=ROOT / "charts",
        data_dir=ROOT / "data",
    )


CONFIG = load() if os.getenv("TELEGRAM_BOT_TOKEN") else None  # lazy for import-time safety

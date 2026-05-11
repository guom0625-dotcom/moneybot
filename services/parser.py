"""Parse user input into a normalized ticker with market type.

Detection priority:
  1. Pure 6-digit number       → KRX stock
  2. Coin alias (BTC, ETH ...) → Upbit (KRW-XXX)
  3. Korean text               → KRX stock by name (pykrx lookup)
  4. Otherwise                 → US ticker (yfinance)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

Market = Literal["KRX", "US", "COIN"]


@dataclass(frozen=True)
class Ticker:
    market: Market
    symbol: str          # canonical id shown to user (e.g., "005930", "AAPL", "KRW-BTC")
    display_name: str    # what we show to the user
    raw_input: str
    yf_symbol: str | None = None  # yfinance lookup symbol (e.g., "005930.KS")


# Common coin aliases. Anything else falls through to US ticker resolution.
COIN_ALIASES: dict[str, str] = {
    "BTC": "KRW-BTC",
    "ETH": "KRW-ETH",
    "XRP": "KRW-XRP",
    "SOL": "KRW-SOL",
    "DOGE": "KRW-DOGE",
    "ADA": "KRW-ADA",
    "AVAX": "KRW-AVAX",
    "MATIC": "KRW-MATIC",
    "DOT": "KRW-DOT",
    "LINK": "KRW-LINK",
    "TRX": "KRW-TRX",
    "BNB": "KRW-BNB",
    "비트코인": "KRW-BTC",
    "이더리움": "KRW-ETH",
    "리플": "KRW-XRP",
    "솔라나": "KRW-SOL",
    "도지코인": "KRW-DOGE",
}

KOREAN_RE = re.compile(r"[가-힣]")
KRX_CODE_RE = re.compile(r"^\d{6}$")


@lru_cache(maxsize=1)
def _krx_listing() -> dict[str, tuple[str, str]]:
    """Return {name_or_code: (code, market)} where market is 'KOSPI'/'KOSDAQ'."""
    try:
        import FinanceDataReader as fdr
    except ImportError:
        return {}

    try:
        df = fdr.StockListing("KRX")
    except Exception:
        return {}

    if df is None or df.empty:
        return {}

    out: dict[str, tuple[str, str]] = {}
    for _, row in df.iterrows():
        code = str(row.get("Code", "")).strip()
        name = str(row.get("Name", "")).strip()
        market = str(row.get("Market", "KOSPI")).strip().upper()
        if not code or not name:
            continue
        market = "KOSDAQ" if "KOSDAQ" in market else "KOSPI"
        out[name] = (code, market)
        out[code] = (code, market)
    return out


def _krx_name_map() -> dict[str, str]:
    """Backward-compat helper used by debug code: name -> code."""
    return {k: v[0] for k, v in _krx_listing().items()}


def parse(text: str) -> Ticker | None:
    raw = text.strip()
    if not raw:
        return None

    upper = raw.upper()
    listing = _krx_listing()

    # 1. KRX 6-digit code
    if KRX_CODE_RE.match(raw):
        market_kind = listing.get(raw, (raw, "KOSPI"))[1]
        suffix = ".KQ" if market_kind == "KOSDAQ" else ".KS"
        return Ticker(
            market="KRX",
            symbol=raw,
            display_name=raw,
            raw_input=raw,
            yf_symbol=f"{raw}{suffix}",
        )

    # 2. Coin alias
    coin_key = upper if upper in COIN_ALIASES else (raw if raw in COIN_ALIASES else None)
    if coin_key:
        return Ticker(
            market="COIN",
            symbol=COIN_ALIASES[coin_key],
            display_name=coin_key if coin_key.isascii() else raw,
            raw_input=raw,
        )

    # 3. Korean text → KRX by name
    if KOREAN_RE.search(raw):
        if raw in listing:
            code, market_kind = listing[raw]
            suffix = ".KQ" if market_kind == "KOSDAQ" else ".KS"
            return Ticker(
                market="KRX",
                symbol=code,
                display_name=raw,
                raw_input=raw,
                yf_symbol=f"{code}{suffix}",
            )
        return None

    # 4. Default: US ticker (yfinance accepts the symbol verbatim)
    return Ticker(
        market="US",
        symbol=upper,
        display_name=upper,
        raw_input=raw,
        yf_symbol=upper,
    )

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
    symbol: str          # canonical id used by the data fetcher
    display_name: str    # what we show to the user
    raw_input: str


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
def _krx_name_map() -> dict[str, str]:
    """Build {name: ticker} lookup once. KOSPI + KOSDAQ."""
    try:
        from pykrx import stock
    except ImportError:
        return {}

    name_to_code: dict[str, str] = {}
    # pykrx requires a date; use a recent business date.
    from datetime import datetime, timedelta

    for offset in range(0, 7):
        date = (datetime.now() - timedelta(days=offset)).strftime("%Y%m%d")
        try:
            for market in ("KOSPI", "KOSDAQ"):
                tickers = stock.get_market_ticker_list(date, market=market)
                for code in tickers:
                    name = stock.get_market_ticker_name(code)
                    if name:
                        name_to_code[name] = code
            if name_to_code:
                break
        except Exception:
            continue
    return name_to_code


def parse(text: str) -> Ticker | None:
    raw = text.strip()
    if not raw:
        return None

    upper = raw.upper()

    # 1. KRX 6-digit code
    if KRX_CODE_RE.match(raw):
        return Ticker(market="KRX", symbol=raw, display_name=raw, raw_input=raw)

    # 2. Coin alias
    if upper in COIN_ALIASES:
        return Ticker(
            market="COIN",
            symbol=COIN_ALIASES[upper],
            display_name=upper if upper.isascii() else raw,
            raw_input=raw,
        )
    if raw in COIN_ALIASES:
        return Ticker(
            market="COIN",
            symbol=COIN_ALIASES[raw],
            display_name=raw,
            raw_input=raw,
        )

    # 3. Korean text → KRX by name
    if KOREAN_RE.search(raw):
        names = _krx_name_map()
        if raw in names:
            return Ticker(
                market="KRX",
                symbol=names[raw],
                display_name=raw,
                raw_input=raw,
            )
        # try suffix-trimmed variants ("삼성전자우" handled directly above; here we
        # only fall through if no exact match)
        return None

    # 4. Default: US ticker (yfinance accepts the symbol verbatim)
    return Ticker(market="US", symbol=upper, display_name=upper, raw_input=raw)

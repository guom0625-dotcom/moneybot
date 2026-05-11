"""Parse user input into a normalized ticker with market type.

Detection priority:
  1. Pure 6-digit number       → KRX stock
  2. Coin alias (BTC, ETH ...) → Upbit (KRW-XXX)
  3. Korean text               → KRX stock:
        a) exact name match
        b) substring match → highest market-cap candidate
  4. Otherwise                 → US ticker (yfinance)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal

Market = Literal["KRX", "US", "COIN"]


@dataclass(frozen=True)
class Ticker:
    market: Market
    symbol: str          # canonical id shown to user (e.g., "005930", "AAPL", "KRW-BTC")
    display_name: str    # what we show to the user
    raw_input: str
    yf_symbol: str | None = None
    fuzzy: bool = False  # True when matched by substring rather than exact
    alternatives: tuple[tuple[str, str], ...] = field(default_factory=tuple)


# Common coin aliases. Anything else falls through to US ticker resolution.
COIN_ALIASES: dict[str, str] = {
    "BTC": "KRW-BTC", "ETH": "KRW-ETH", "XRP": "KRW-XRP", "SOL": "KRW-SOL",
    "DOGE": "KRW-DOGE", "ADA": "KRW-ADA", "AVAX": "KRW-AVAX", "MATIC": "KRW-MATIC",
    "DOT": "KRW-DOT", "LINK": "KRW-LINK", "TRX": "KRW-TRX", "BNB": "KRW-BNB",
    "비트코인": "KRW-BTC", "이더리움": "KRW-ETH", "리플": "KRW-XRP",
    "솔라나": "KRW-SOL", "도지코인": "KRW-DOGE",
}

KOREAN_RE = re.compile(r"[가-힣]")
KRX_CODE_RE = re.compile(r"^\d{6}$")

MAX_ALTERNATIVES = 4


@dataclass(frozen=True)
class _Record:
    name: str
    code: str
    market: str   # "KOSPI" / "KOSDAQ"
    marcap: int   # for tie-breaking


@lru_cache(maxsize=1)
def _krx_records() -> tuple[_Record, ...]:
    try:
        import FinanceDataReader as fdr
    except ImportError:
        return ()
    try:
        df = fdr.StockListing("KRX")
    except Exception:
        return ()
    if df is None or df.empty:
        return ()

    out: list[_Record] = []
    for _, row in df.iterrows():
        code = str(row.get("Code", "")).strip()
        name = str(row.get("Name", "")).strip()
        market = str(row.get("Market", "KOSPI")).strip().upper()
        if not code or not name:
            continue
        marcap_raw = row.get("Marcap")
        try:
            marcap = int(marcap_raw) if marcap_raw is not None else 0
        except (TypeError, ValueError):
            marcap = 0
        out.append(
            _Record(
                name=name,
                code=code,
                market=("KOSDAQ" if "KOSDAQ" in market else "KOSPI"),
                marcap=marcap,
            )
        )
    return tuple(out)


@lru_cache(maxsize=1)
def _krx_lookup() -> dict[str, _Record]:
    """Exact-match dictionary keyed by both name and code."""
    out: dict[str, _Record] = {}
    for rec in _krx_records():
        out[rec.name] = rec
        out[rec.code] = rec
    return out


def _build_ticker(rec: _Record, raw: str, fuzzy: bool, alternates: list[_Record]) -> Ticker:
    suffix = ".KQ" if rec.market == "KOSDAQ" else ".KS"
    return Ticker(
        market="KRX",
        symbol=rec.code,
        display_name=rec.name,
        raw_input=raw,
        yf_symbol=f"{rec.code}{suffix}",
        fuzzy=fuzzy,
        alternatives=tuple((a.name, a.code) for a in alternates),
    )


def parse(text: str) -> Ticker | None:
    raw = text.strip()
    if not raw:
        return None

    upper = raw.upper()
    lookup = _krx_lookup()

    # 1. KRX 6-digit code
    if KRX_CODE_RE.match(raw):
        rec = lookup.get(raw)
        if rec:
            return _build_ticker(rec, raw, fuzzy=False, alternates=[])
        # Code not in listing — fall back to KOSPI suffix as best guess
        return Ticker(
            market="KRX",
            symbol=raw,
            display_name=raw,
            raw_input=raw,
            yf_symbol=f"{raw}.KS",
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

    # 3. Korean text → KRX
    if KOREAN_RE.search(raw):
        # 3a. Exact match
        if raw in lookup:
            return _build_ticker(lookup[raw], raw, fuzzy=False, alternates=[])

        # 3b. Substring match (case/whitespace-insensitive)
        needle = raw.replace(" ", "")
        matches = [
            rec for rec in _krx_records()
            if needle in rec.name.replace(" ", "")
        ]
        if not matches:
            return None
        # Sort: exact > prefix > substring; then by marcap desc; then shorter name.
        matches.sort(
            key=lambda r: (
                0 if r.name == raw else (1 if r.name.startswith(raw) else 2),
                -r.marcap,
                len(r.name),
            )
        )
        best = matches[0]
        alternates = matches[1 : 1 + MAX_ALTERNATIVES]
        return _build_ticker(best, raw, fuzzy=(best.name != raw), alternates=alternates)

    # 4. Default: US ticker (yfinance accepts the symbol verbatim)
    return Ticker(
        market="US",
        symbol=upper,
        display_name=upper,
        raw_input=raw,
        yf_symbol=upper,
    )

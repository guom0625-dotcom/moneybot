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

    out: list[_Record] = []

    # Regular stocks (KOSPI / KOSDAQ)
    try:
        df = fdr.StockListing("KRX")
        if df is not None and not df.empty:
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
    except Exception:
        pass

    # ETFs are excluded from "KRX" listing — fetch separately.
    # All Korean ETFs are listed on KRX, so .KS suffix works via yfinance.
    try:
        etf_df = fdr.StockListing("ETF/KR")
        if etf_df is not None and not etf_df.empty:
            seen_codes = {r.code for r in out}
            for _, row in etf_df.iterrows():
                code = str(row.get("Symbol", "")).strip()
                name = str(row.get("Name", "")).strip()
                if not code or not name or code in seen_codes:
                    continue
                marcap_raw = row.get("MarCap")
                try:
                    marcap = int(marcap_raw) if marcap_raw is not None else 0
                except (TypeError, ValueError):
                    marcap = 0
                out.append(
                    _Record(name=name, code=code, market="KOSPI", marcap=marcap)
                )
                seen_codes.add(code)
    except Exception:
        pass

    return tuple(out)


@lru_cache(maxsize=1)
def _krx_lookup() -> dict[str, _Record]:
    """Exact-match dictionary keyed by both name and code."""
    out: dict[str, _Record] = {}
    for rec in _krx_records():
        out[rec.name] = rec
        out[rec.code] = rec
    return out


@lru_cache(maxsize=1)
def _krx_lookup_normalized() -> dict[str, _Record]:
    """Lookup keyed by name with spaces stripped + uppercased.
    Catches input like 'KODEX200' or 'kodex 200'."""
    out: dict[str, _Record] = {}
    # Sort by marcap desc so collisions favor the larger fund.
    for rec in sorted(_krx_records(), key=lambda r: -r.marcap):
        key = rec.name.replace(" ", "").upper()
        out.setdefault(key, rec)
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

    # 3. Exact KRX listing match (works for any script — catches
    # English ETF names like "KODEX 200" without going to US fallback)
    if raw in lookup:
        return _build_ticker(lookup[raw], raw, fuzzy=False, alternates=[])

    # 4. Normalized exact match (case + whitespace insensitive).
    # Handles "kodex 200", "KODEX200", "삼성 전자", etc.
    norm = raw.replace(" ", "").upper()
    norm_lookup = _krx_lookup_normalized()
    if norm in norm_lookup:
        rec = norm_lookup[norm]
        return _build_ticker(rec, raw, fuzzy=(rec.name != raw), alternates=[])

    # 5. Substring match. For Korean input always; for English-only
    # input only when the query is long enough to avoid spurious matches
    # (e.g. "KO" shouldn't grab "KODEX 200").
    has_korean = bool(KOREAN_RE.search(raw))
    if has_korean or len(norm) >= 4:
        matches = [
            rec for rec in _krx_records()
            if norm in rec.name.replace(" ", "").upper()
        ]
        if matches:
            matches.sort(
                key=lambda r: (
                    0 if r.name == raw else (1 if r.name.startswith(raw) else 2),
                    -r.marcap,
                    len(r.name),
                )
            )
            best = matches[0]
            alternates = matches[1 : 1 + MAX_ALTERNATIVES]
            return _build_ticker(best, raw, fuzzy=True, alternates=alternates)

    # If input has Korean but nothing matched, give up (don't try US).
    if has_korean:
        return None

    # 6. Default: US ticker (yfinance accepts the symbol verbatim)
    return Ticker(
        market="US",
        symbol=upper,
        display_name=upper,
        raw_input=raw,
        yf_symbol=upper,
    )


def parse_with_code_fallback(text: str, code: str | None = None) -> Ticker | None:
    """Same as parse() but if name lookup fails and a 6-digit code is provided,
    falls back to that code. Use when extracting from sources that include both
    name and code (e.g. brokerage screenshots).
    """
    t = parse(text)
    if t is not None:
        return t
    if code and KRX_CODE_RE.match(code):
        return parse(code)
    return None

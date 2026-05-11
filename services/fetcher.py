"""Unified data fetcher across KRX / US / Coin markets.

Returns a pandas DataFrame with columns: Open, High, Low, Close, Volume
indexed by date. Plus a Quote with current snapshot.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd

from services.parser import Ticker


@dataclass
class Quote:
    price: float
    change: float        # absolute
    change_pct: float    # %
    volume: float
    high_52w: float | None
    low_52w: float | None
    currency: str        # "KRW" / "USD"


@dataclass
class Fundamentals:
    market_cap: float | None
    per: float | None
    per_label: str        # "PER" or "PER(예상)"
    pbr: float | None
    eps: float | None
    roe_pct: float | None         # %
    div_yield_pct: float | None   # %
    beta: float | None
    sector: str | None
    industry: str | None
    currency: str


def fetch_history(ticker: Ticker, months: int = 6) -> pd.DataFrame:
    if ticker.market in ("KRX", "US"):
        symbol = ticker.yf_symbol or ticker.symbol
        return _fetch_yf(symbol, months)
    if ticker.market == "COIN":
        return _fetch_coin(ticker.symbol, months)
    raise ValueError(f"Unknown market: {ticker.market}")


def fetch_quote(ticker: Ticker, df: pd.DataFrame | None = None) -> Quote:
    if df is None:
        df = fetch_history(ticker, months=12)
    if df is None or df.empty:
        raise RuntimeError(f"No data available for {ticker.symbol}")

    last = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else last
    price = float(last["Close"])
    prev_close = float(prev["Close"])
    change = price - prev_close
    change_pct = (change / prev_close * 100) if prev_close else 0.0

    cutoff = df.index.max() - pd.Timedelta(days=365)
    last_year = df[df.index >= cutoff]
    high_52w = float(last_year["High"].max()) if not last_year.empty else None
    low_52w = float(last_year["Low"].min()) if not last_year.empty else None

    currency = "USD" if ticker.market == "US" else "KRW"

    return Quote(
        price=price,
        change=change,
        change_pct=change_pct,
        volume=float(last["Volume"]),
        high_52w=high_52w,
        low_52w=low_52w,
        currency=currency,
    )


# --- yfinance (KRX with .KS/.KQ, US plain) -----------------------------

def _fetch_yf(symbol: str, months: int) -> pd.DataFrame:
    import yfinance as yf

    period = _months_to_yf_period(months)
    df = yf.download(symbol, period=period, interval="1d", progress=False, auto_adjust=False)
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df[["Open", "High", "Low", "Close", "Volume"]]


def fetch_fundamentals(ticker: Ticker) -> Fundamentals | None:
    """Pull common fundamentals via yfinance .info. Coins return None."""
    if ticker.market == "COIN":
        return None
    symbol = ticker.yf_symbol or ticker.symbol
    try:
        import yfinance as yf
        info = yf.Ticker(symbol).info
    except Exception:
        return None
    if not info:
        return None

    per = info.get("trailingPE")
    per_label = "PER"
    if per is None:
        per = info.get("forwardPE")
        per_label = "PER(예상)"

    eps = info.get("trailingEps")
    if eps is None:
        eps = info.get("forwardEps")

    roe = info.get("returnOnEquity")
    roe_pct = float(roe) * 100 if roe not in (None, 0) else None

    div = info.get("dividendYield")
    # yfinance currently returns dividend yield in percent already (e.g. 0.55 = 0.55%).
    div_pct = float(div) if div not in (None, 0) else None

    currency = "USD" if ticker.market == "US" else "KRW"

    return Fundamentals(
        market_cap=_to_float(info.get("marketCap")),
        per=_to_float(per),
        per_label=per_label,
        pbr=_to_float(info.get("priceToBook")),
        eps=_to_float(eps),
        roe_pct=roe_pct,
        div_yield_pct=div_pct,
        beta=_to_float(info.get("beta")),
        sector=info.get("sector") or None,
        industry=info.get("industry") or None,
        currency=currency,
    )


def _to_float(v) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _months_to_yf_period(months: int) -> str:
    if months <= 1:
        return "1mo"
    if months <= 3:
        return "3mo"
    if months <= 6:
        return "6mo"
    if months <= 12:
        return "1y"
    return "2y"


# --- COIN (Upbit) ------------------------------------------------------

def _fetch_coin(symbol: str, months: int) -> pd.DataFrame:
    import pyupbit

    count = min(months * 31, 365)
    df = pyupbit.get_ohlcv(symbol, interval="day", count=count)
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.rename(
        columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        }
    )[["Open", "High", "Low", "Close", "Volume"]]
    return df

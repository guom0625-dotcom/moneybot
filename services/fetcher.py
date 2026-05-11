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


def fetch_history(ticker: Ticker, months: int = 6) -> pd.DataFrame:
    if ticker.market == "KRX":
        return _fetch_krx(ticker.symbol, months)
    if ticker.market == "US":
        return _fetch_us(ticker.symbol, months)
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


# --- KRX ---------------------------------------------------------------

def _fetch_krx(code: str, months: int) -> pd.DataFrame:
    from pykrx import stock

    end = datetime.now()
    start = end - timedelta(days=months * 31)
    df = stock.get_market_ohlcv(
        start.strftime("%Y%m%d"),
        end.strftime("%Y%m%d"),
        code,
    )
    # pykrx columns: 시가 고가 저가 종가 거래량 등락률
    df = df.rename(
        columns={
            "시가": "Open",
            "고가": "High",
            "저가": "Low",
            "종가": "Close",
            "거래량": "Volume",
        }
    )[["Open", "High", "Low", "Close", "Volume"]]
    df.index = pd.to_datetime(df.index)
    return df


# --- US ----------------------------------------------------------------

def _fetch_us(symbol: str, months: int) -> pd.DataFrame:
    import yfinance as yf

    period = _months_to_yf_period(months)
    df = yf.download(symbol, period=period, interval="1d", progress=False, auto_adjust=False)
    if df.empty:
        return df
    # yfinance returns MultiIndex columns when given a single symbol in some versions
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df[["Open", "High", "Low", "Close", "Volume"]]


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

"""Market index / FX / commodity quotes via yfinance for the morning brief."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class IndexQuote:
    name: str
    symbol: str
    price: float
    change_pct: float
    unit: str = ""


_KOREA_INDICES = [
    ("코스피", "^KS11"),
    ("코스닥", "^KQ11"),
]

_GLOBAL_INDICES = [
    ("S&P 500", "^GSPC"),
    ("나스닥", "^IXIC"),
    ("다우", "^DJI"),
    ("니케이", "^N225"),
    ("상해종합", "000001.SS"),
]

_FX = [
    ("달러/원", "USDKRW=X", "원"),
    ("엔/원", "JPYKRW=X", "원"),
    ("유로/원", "EURKRW=X", "원"),
]

_COMMODITIES = [
    ("WTI 원유", "CL=F", "$"),
    ("금", "GC=F", "$"),
    ("비트코인", "BTC-USD", "$"),
]


def korea_indices() -> list[IndexQuote]:
    return _fetch_group(_KOREA_INDICES)


def global_indices() -> list[IndexQuote]:
    return _fetch_group(_GLOBAL_INDICES)


def fx_rates() -> list[IndexQuote]:
    return _fetch_group([(n, s) for n, s, _ in _FX], units=[u for _, _, u in _FX])


def commodities() -> list[IndexQuote]:
    return _fetch_group(
        [(n, s) for n, s, _ in _COMMODITIES],
        units=[u for _, _, u in _COMMODITIES],
    )


def _fetch_group(items: list[tuple[str, str]], units: list[str] | None = None) -> list[IndexQuote]:
    import yfinance as yf

    out: list[IndexQuote] = []
    for i, (name, symbol) in enumerate(items):
        unit = units[i] if units else ""
        try:
            df = yf.download(
                symbol, period="5d", interval="1d",
                progress=False, auto_adjust=False,
            )
            if df is None or df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            close = df["Close"].dropna()
            if len(close) < 1:
                continue
            last = float(close.iloc[-1])
            prev = float(close.iloc[-2]) if len(close) >= 2 else last
            pct = (last - prev) / prev * 100 if prev else 0.0
            out.append(IndexQuote(name=name, symbol=symbol, price=last,
                                  change_pct=pct, unit=unit))
        except Exception:
            continue
    return out

"""Technical indicators (MA / RSI / MACD / Bollinger).

Pure pandas/numpy — no TA-Lib so it builds cleanly on Termux ARM.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Indicators:
    ma5: float | None
    ma20: float | None
    ma60: float | None
    rsi14: float | None
    macd: float | None
    macd_signal: float | None
    macd_hist: float | None
    bb_upper: float | None
    bb_mid: float | None
    bb_lower: float | None
    support: float | None
    resistance: float | None


def with_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Attach indicator columns to OHLCV df. Returns a new df."""
    out = df.copy()
    close = out["Close"]

    out["MA5"] = close.rolling(5).mean()
    out["MA20"] = close.rolling(20).mean()
    out["MA60"] = close.rolling(60).mean()

    out["RSI14"] = _rsi(close, 14)

    macd, signal, hist = _macd(close)
    out["MACD"] = macd
    out["MACD_SIGNAL"] = signal
    out["MACD_HIST"] = hist

    upper, mid, lower = _bbands(close, 20, 2)
    out["BB_UPPER"] = upper
    out["BB_MID"] = mid
    out["BB_LOWER"] = lower

    return out


def summarize(df_with_ind: pd.DataFrame) -> Indicators:
    last = df_with_ind.iloc[-1]
    # Support/resistance: rolling 60d low/high (excluding current bar)
    window = df_with_ind.tail(60)
    return Indicators(
        ma5=_get(last, "MA5"),
        ma20=_get(last, "MA20"),
        ma60=_get(last, "MA60"),
        rsi14=_get(last, "RSI14"),
        macd=_get(last, "MACD"),
        macd_signal=_get(last, "MACD_SIGNAL"),
        macd_hist=_get(last, "MACD_HIST"),
        bb_upper=_get(last, "BB_UPPER"),
        bb_mid=_get(last, "BB_MID"),
        bb_lower=_get(last, "BB_LOWER"),
        support=float(window["Low"].min()) if not window.empty else None,
        resistance=float(window["High"].max()) if not window.empty else None,
    )


def _get(row: pd.Series, key: str) -> float | None:
    val = row.get(key)
    if val is None or pd.isna(val):
        return None
    return float(val)


def _rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def _macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd = ema_fast - ema_slow
    sig = macd.ewm(span=signal, adjust=False).mean()
    hist = macd - sig
    return macd, sig, hist


def _bbands(series: pd.Series, period: int = 20, num_std: float = 2):
    mid = series.rolling(period).mean()
    std = series.rolling(period).std()
    upper = mid + num_std * std
    lower = mid - num_std * std
    return upper, mid, lower


def interpret(ind: Indicators, current_price: float) -> list[str]:
    """Plain-text bullets describing the indicator state."""
    bullets: list[str] = []

    if ind.rsi14 is not None:
        if ind.rsi14 >= 70:
            bullets.append(f"RSI {ind.rsi14:.0f} → 과매수권")
        elif ind.rsi14 <= 30:
            bullets.append(f"RSI {ind.rsi14:.0f} → 과매도권")
        else:
            bullets.append(f"RSI {ind.rsi14:.0f} → 중립")

    if ind.macd is not None and ind.macd_signal is not None:
        if ind.macd > ind.macd_signal:
            bullets.append("MACD: 시그널선 위 → 상승 모멘텀")
        else:
            bullets.append("MACD: 시그널선 아래 → 하락 모멘텀")

    if ind.ma20 is not None:
        if current_price > ind.ma20:
            bullets.append("MA20 위에서 거래 → 단기 우상향")
        else:
            bullets.append("MA20 아래에서 거래 → 단기 약세")

    if ind.bb_upper is not None and ind.bb_lower is not None:
        if current_price >= ind.bb_upper:
            bullets.append("볼린저 상단 돌파 → 단기 과열 가능")
        elif current_price <= ind.bb_lower:
            bullets.append("볼린저 하단 이탈 → 단기 침체 가능")
        else:
            bullets.append("볼린저 밴드 내 → 정상 변동")

    return bullets

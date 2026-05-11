"""Render candlestick chart with MA / RSI / MACD as a PNG file."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd

from services.parser import Ticker

_KOREAN_FONT_LOADED = False


def _ensure_korean_font() -> None:
    """Best-effort: register a Korean font if available so labels don't break."""
    global _KOREAN_FONT_LOADED
    if _KOREAN_FONT_LOADED:
        return

    candidates = [
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/system/fonts/NotoSansCJK-Regular.ttc",
    ]
    for path in candidates:
        if Path(path).exists():
            from matplotlib import font_manager

            font_manager.fontManager.addfont(path)
            name = font_manager.FontProperties(fname=path).get_name()
            plt.rcParams["font.family"] = name
            plt.rcParams["axes.unicode_minus"] = False
            _KOREAN_FONT_LOADED = True
            return
    # No font found — fall back silently. Korean glyphs may render as boxes.
    _KOREAN_FONT_LOADED = True


def render(df: pd.DataFrame, ticker: Ticker, out_dir: Path) -> Path:
    _ensure_korean_font()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{ticker.symbol.replace('/', '_')}.png"

    plot_df = df.tail(120).copy()  # ~6 months of trading days

    addplots = []
    if "MA5" in plot_df:
        addplots.append(mpf.make_addplot(plot_df["MA5"], color="#ff7043", width=0.9))
    if "MA20" in plot_df:
        addplots.append(mpf.make_addplot(plot_df["MA20"], color="#42a5f5", width=0.9))
    if "MA60" in plot_df:
        addplots.append(mpf.make_addplot(plot_df["MA60"], color="#7e57c2", width=0.9))

    if "RSI14" in plot_df:
        addplots.append(
            mpf.make_addplot(plot_df["RSI14"], panel=2, color="#26a69a", ylabel="RSI")
        )
    if "MACD" in plot_df and "MACD_SIGNAL" in plot_df:
        addplots.append(
            mpf.make_addplot(plot_df["MACD"], panel=3, color="#ef5350", ylabel="MACD")
        )
        addplots.append(
            mpf.make_addplot(plot_df["MACD_SIGNAL"], panel=3, color="#42a5f5")
        )

    style = mpf.make_mpf_style(
        base_mpf_style="yahoo",
        rc={"font.family": plt.rcParams.get("font.family", "DejaVu Sans")},
    )

    mpf.plot(
        plot_df,
        type="candle",
        style=style,
        addplot=addplots,
        volume=True,
        figratio=(16, 10),
        figscale=1.0,
        title=f"\n{ticker.display_name} ({ticker.symbol})",
        panel_ratios=(6, 2, 2, 2),
        savefig=dict(fname=str(out_path), dpi=120, bbox_inches="tight"),
    )
    return out_path

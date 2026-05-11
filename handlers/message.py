"""Free-text message handler — basic analysis (no AI, fast).

For AI-powered analysis use /ai (or /전망) — see handlers/ai.py.
"""
from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from services import ai_analyst, analyzer, chart, fetcher, parser

logger = logging.getLogger(__name__)


async def analyze_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.message.text or "").strip()
    cfg = context.bot_data["config"]

    ticker = parser.parse(text)
    if ticker is None:
        await update.message.reply_text(
            f"'{text}' — 종목을 찾지 못했습니다.\n"
            "정확한 한국 종목명, 6자리 코드, 미국 티커, 또는 코인 심볼을 보내주세요."
        )
        return

    status = await update.message.reply_text(
        f"🔍 {ticker.display_name} 조회 중..."
    )

    try:
        result = await asyncio.to_thread(_run_analysis, ticker, cfg, False)
    except Exception as e:
        logger.exception("Analysis failed for %s", ticker)
        await status.edit_text(f"❌ 분석 실패: {type(e).__name__}: {e}")
        return

    chart_path, quote_text, indicator_text, fundamentals_text, _ai = result
    caption_parts = [quote_text, indicator_text]
    if fundamentals_text:
        caption_parts.append(fundamentals_text)
    fuzzy_hint = _fuzzy_hint(ticker)
    if fuzzy_hint:
        caption_parts.insert(0, fuzzy_hint)
    caption_parts.append(
        f"💡 AI 전망 /ai {ticker.display_name}   |   용어 설명 /terms"
    )
    caption = "\n\n".join(caption_parts)

    try:
        with open(chart_path, "rb") as f:
            await update.message.reply_photo(
                photo=f, caption=caption, parse_mode=ParseMode.HTML
            )
    except Exception:
        logger.exception("Photo send failed")
        try:
            with open(chart_path, "rb") as f:
                await update.message.reply_photo(photo=f)
            await update.message.reply_text(_strip_html(caption))
        except Exception as e2:
            logger.exception("Plain photo send also failed")
            await status.edit_text(f"❌ 차트 전송 실패: {type(e2).__name__}: {e2}")
            return

    try:
        await status.delete()
    except Exception:
        pass


def _strip_html(text: str) -> str:
    import re

    return re.sub(r"<[^>]+>", "", text)


def _fuzzy_hint(ticker: parser.Ticker) -> str | None:
    """Tell the user we picked a substring match and list other candidates."""
    if not ticker.fuzzy:
        return None
    line = f"🔎 '{ticker.raw_input}' → <b>{ticker.display_name}</b>로 매칭"
    if ticker.alternatives:
        others = " · ".join(f"{name}({code})" for name, code in ticker.alternatives)
        line += f"\n   다른 후보: {others}"
    return line


def _run_analysis(ticker: parser.Ticker, cfg, include_ai: bool = True) -> tuple:
    """Synchronous orchestration — runs in threadpool.

    Returns (chart_path, quote_text, indicator_text, fundamentals_text, ai_text_or_None).
    Set include_ai=False to skip the Gemini call (faster, no quota use).
    """
    df = fetcher.fetch_history(ticker, months=6)
    if df is None or df.empty:
        raise RuntimeError("데이터를 가져오지 못했습니다.")

    df_ind = analyzer.with_indicators(df)
    quote = fetcher.fetch_quote(ticker, df=df_ind)
    ind = analyzer.summarize(df_ind)

    chart_path = chart.render(df_ind, ticker, cfg.chart_dir)

    quote_text = _format_quote(ticker, quote)
    indicator_text = _format_indicators(ind, quote.price)

    fundamentals = fetcher.fetch_fundamentals(ticker)
    fundamentals_text = _format_fundamentals(fundamentals) if fundamentals else ""

    ai_text = None
    if include_ai:
        ai_text = ai_analyst.analyze(
            ticker=ticker,
            quote=quote,
            ind=ind,
            api_key=cfg.gemini_api_key,
            model_name=cfg.gemini_model,
        )

    return chart_path, quote_text, indicator_text, fundamentals_text, ai_text


def _format_quote(ticker: parser.Ticker, q) -> str:
    arrow = "📈" if q.change >= 0 else "📉"
    cur = q.currency
    fmt_price = f"{q.price:,.0f}" if cur == "KRW" else f"{q.price:,.2f}"
    fmt_change = f"{q.change:+,.0f}" if cur == "KRW" else f"{q.change:+,.2f}"

    lines = [
        f"<b>📊 {ticker.display_name} ({ticker.symbol})</b>",
        "",
        f"💰 현재가: {fmt_price} {cur}",
        f"{arrow} 전일대비: {fmt_change} ({q.change_pct:+.2f}%)",
        f"📊 거래량: {q.volume:,.0f}",
    ]
    if q.high_52w and q.low_52w:
        if cur == "KRW":
            hi, lo = f"{q.high_52w:,.0f}", f"{q.low_52w:,.0f}"
        else:
            hi, lo = f"{q.high_52w:,.2f}", f"{q.low_52w:,.2f}"
        lines.append(f"⤴️ 52주 최고: {hi} {cur}")
        lines.append(f"⤵️ 52주 최저: {lo} {cur}")
    return "\n".join(lines)


def _format_indicators(ind, price: float) -> str:
    bullets = analyzer.interpret(ind, price)
    body = "\n".join(f"• {b}" for b in bullets) if bullets else "• 데이터 부족"
    extra = []
    if ind.support is not None and ind.resistance is not None:
        extra.append(f"\n🎯 지지: {ind.support:,.2f} / 저항: {ind.resistance:,.2f}")
    return f"<b>🔍 기술적 분석</b>\n{body}{''.join(extra)}"


def _format_fundamentals(f) -> str:
    cur = f.currency
    lines = ["<b>📐 펀더멘털</b>"]
    if f.market_cap is not None:
        lines.append(f"• 시가총액: {_humanize_money(f.market_cap, cur)}")
    if f.per is not None:
        lines.append(f"• {f.per_label}: {f.per:,.2f}배")
    if f.pbr is not None:
        lines.append(f"• PBR: {f.pbr:,.2f}배")
    if f.eps is not None:
        eps_fmt = f"{f.eps:,.0f}" if cur == "KRW" else f"{f.eps:,.2f}"
        lines.append(f"• EPS: {eps_fmt} {cur}")
    if f.roe_pct is not None:
        lines.append(f"• ROE: {f.roe_pct:.2f}%")
    if f.div_yield_pct is not None:
        lines.append(f"• 배당수익률: {f.div_yield_pct:.2f}%")
    if f.beta is not None:
        lines.append(f"• 베타: {f.beta:.2f}")
    if f.sector:
        sector = f"{f.sector} / {f.industry}" if f.industry else f.sector
        lines.append(f"• 업종: {sector}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _humanize_money(value: float, currency: str) -> str:
    """Format big numbers in Korean (조/억) for KRW, B/M for USD."""
    if currency == "KRW":
        if value >= 1e12:
            return f"{value / 1e12:,.2f}조 KRW"
        if value >= 1e8:
            return f"{value / 1e8:,.0f}억 KRW"
        return f"{value:,.0f} KRW"
    # USD / others
    if value >= 1e12:
        return f"${value / 1e12:,.2f}T"
    if value >= 1e9:
        return f"${value / 1e9:,.2f}B"
    if value >= 1e6:
        return f"${value / 1e6:,.2f}M"
    return f"${value:,.0f}"

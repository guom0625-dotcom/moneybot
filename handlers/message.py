"""Free-text message handler — the main analysis flow."""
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
        f"🔍 {ticker.display_name} 분석 중... 잠시만 기다려주세요."
    )

    try:
        # All blocking work runs in threadpool so we don't choke the asyncio loop.
        result = await asyncio.to_thread(_run_analysis, ticker, cfg)
    except Exception as e:
        logger.exception("Analysis failed for %s", ticker)
        await status.edit_text(f"❌ 분석 실패: {type(e).__name__}: {e}")
        return

    chart_path, quote_text, indicator_text, ai_text = result

    caption = f"{quote_text}\n\n{indicator_text}"
    try:
        with open(chart_path, "rb") as f:
            await update.message.reply_photo(
                photo=f, caption=caption, parse_mode=ParseMode.HTML
            )
    except Exception as e:
        logger.exception("Photo send failed")
        # Fall back to plain text if Telegram rejects HTML / caption.
        try:
            with open(chart_path, "rb") as f:
                await update.message.reply_photo(photo=f)
            await update.message.reply_text(_strip_html(caption))
        except Exception as e2:
            logger.exception("Plain photo send also failed")
            await status.edit_text(f"❌ 차트 전송 실패: {type(e2).__name__}: {e2}")
            return

    try:
        await update.message.reply_text(ai_text)
    except Exception as e:
        logger.exception("AI text send failed")
        await update.message.reply_text(f"⚠️ AI 분석 전송 실패: {type(e).__name__}: {e}")

    try:
        await status.delete()
    except Exception:
        pass


def _strip_html(text: str) -> str:
    import re

    return re.sub(r"<[^>]+>", "", text)


def _run_analysis(ticker: parser.Ticker, cfg) -> tuple:
    """Synchronous orchestration — runs in threadpool."""
    df = fetcher.fetch_history(ticker, months=6)
    if df is None or df.empty:
        raise RuntimeError("데이터를 가져오지 못했습니다.")

    df_ind = analyzer.with_indicators(df)
    quote = fetcher.fetch_quote(ticker, df=df_ind)
    ind = analyzer.summarize(df_ind)

    chart_path = chart.render(df_ind, ticker, cfg.chart_dir)

    quote_text = _format_quote(ticker, quote)
    indicator_text = _format_indicators(ind, quote.price)

    ai_text = ai_analyst.analyze(
        ticker=ticker,
        quote=quote,
        ind=ind,
        api_key=cfg.gemini_api_key,
        model_name=cfg.gemini_model,
    )

    return chart_path, quote_text, indicator_text, ai_text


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

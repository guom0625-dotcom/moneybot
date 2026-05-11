"""/ai (또는 /전망) — AI 뉴스 기반 전망 분석 (텍스트만)."""
from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.ext import ContextTypes

from services import ai_analyst, analyzer, fetcher, parser

logger = logging.getLogger(__name__)


async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            "사용법: /ai <종목>\n예: /ai 삼성전자\n\n"
            "Google 검색 기반 최신 뉴스 + 기술적 지표 해석을 텍스트로 보여줍니다."
        )
        return

    text = " ".join(context.args).strip()
    cfg = context.bot_data["config"]

    ticker = parser.parse(text)
    if ticker is None:
        await update.message.reply_text(f"❌ 종목을 찾지 못했습니다: {text}")
        return

    status = await update.message.reply_text(
        f"🤖 {ticker.display_name} AI 분석 중... (10~30초 소요)"
    )

    try:
        ai_text = await asyncio.to_thread(_run_ai_only, ticker, cfg)
    except Exception as e:
        logger.exception("AI analysis failed for %s", ticker)
        await status.edit_text(f"❌ AI 분석 실패: {type(e).__name__}: {e}")
        return

    try:
        await update.message.reply_text(ai_text)
    except Exception as e:
        logger.exception("AI text send failed")
        await update.message.reply_text(f"⚠️ 전송 실패: {e}")
    try:
        await status.delete()
    except Exception:
        pass


def _run_ai_only(ticker: parser.Ticker, cfg) -> str:
    """Fetch quote + indicators (no chart) and call Gemini."""
    df = fetcher.fetch_history(ticker, months=6)
    if df is None or df.empty:
        raise RuntimeError("데이터를 가져오지 못했습니다.")

    df_ind = analyzer.with_indicators(df)
    quote = fetcher.fetch_quote(ticker, df=df_ind)
    ind = analyzer.summarize(df_ind)

    return ai_analyst.analyze(
        ticker=ticker,
        quote=quote,
        ind=ind,
        api_key=cfg.gemini_api_key,
        model_name=cfg.gemini_model,
    )

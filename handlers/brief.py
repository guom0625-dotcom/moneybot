"""Market briefing — manual /brief or scheduled daily push."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from services import market
from services.format import fmt_money
from services.gemini_retry import call_with_fallback

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")


# --- Public commands & jobs --------------------------------------------

async def brief_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = context.bot_data["config"]
    status = await update.message.reply_text("🌅 시장 브리핑 작성 중...")
    try:
        text = await asyncio.to_thread(_build_brief, cfg)
    except Exception as e:
        logger.exception("Brief failed")
        await status.edit_text(f"❌ 브리핑 실패: {type(e).__name__}: {e}")
        return
    try:
        await status.edit_text(text, parse_mode=ParseMode.HTML)
    except Exception:
        # Fallback in case HTML parse rejects something
        await status.edit_text(text)


async def daily_brief_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = context.bot_data["config"]
    chat_id = cfg.telegram_chat_id
    try:
        text = await asyncio.to_thread(_build_brief, cfg)
    except Exception:
        logger.exception("Daily brief failed")
        return
    try:
        await context.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
    except Exception:
        await context.bot.send_message(chat_id, text)


def schedule_daily_brief(application, brief_time: str) -> None:
    """Register a daily KST job at brief_time (HH:MM)."""
    try:
        hh, mm = map(int, brief_time.split(":"))
    except Exception:
        logger.warning("Invalid BRIEF_TIME=%r, skipping schedule", brief_time)
        return
    when = time(hh, mm, tzinfo=KST)
    application.job_queue.run_daily(
        callback=daily_brief_job,
        time=when,
        name="market-brief",
    )
    logger.info("Daily market brief scheduled at %s KST", brief_time)


# --- Implementation ----------------------------------------------------

def _build_brief(cfg) -> str:
    today = datetime.now(KST).strftime("%Y-%m-%d (%a)")

    sections: list[str] = [f"<b>🌅 시장 브리핑 — {today}</b>"]

    kr = market.korea_indices()
    if kr:
        sections.append("\n<b>━━━ 한국 ━━━</b>\n" + _fmt_index_block(kr))

    glob = market.global_indices()
    if glob:
        sections.append("\n<b>━━━ 미국·아시아 (직전 종가) ━━━</b>\n" + _fmt_index_block(glob))

    fx = market.fx_rates()
    if fx:
        sections.append("\n<b>━━━ 환율 ━━━</b>\n" + _fmt_index_block(fx, decimals=2))

    com = market.commodities()
    if com:
        sections.append("\n<b>━━━ 원자재·코인 ━━━</b>\n" + _fmt_index_block(com, decimals=2))

    # AI-generated 'today's issues' summary
    issues = _ai_issues_summary(cfg)
    if issues:
        sections.append(f"\n<b>━━━ 오늘 주목 이슈 ━━━</b>\n{issues}")

    sections.append(
        "\n<i>⚠️ 시세는 yfinance 기준 종가/지연. 참고용입니다.</i>"
    )
    return "\n".join(sections)


def _fmt_index_block(items, decimals: int = 0) -> str:
    lines = []
    for q in items:
        arrow = "▲" if q.change_pct >= 0 else "▼"
        if decimals == 0:
            price_fmt = f"{q.price:>12,.2f}"
        else:
            price_fmt = f"{q.price:>12,.{decimals}f}"
        lines.append(f"{q.name:<10} {price_fmt}  {arrow} {q.change_pct:+.2f}%")
    return "<pre>" + "\n".join(lines) + "</pre>"


def _ai_issues_summary(cfg) -> str:
    """Ask Gemini (with Search) for today's 3-5 key market issues."""
    from google import genai
    from google.genai import types

    today = datetime.now(KST).strftime("%Y년 %m월 %d일")
    prompt = (
        f"{today} 오늘 한국 주식 시장 투자자가 주목해야 할 핵심 이슈를 "
        "Google 검색으로 찾아 3~5개로 요약해주세요.\n"
        "- 한국 거시 (금리·환율·수급), 글로벌 거시 (미국 지표·연준), 주요 종목/섹터 이슈, "
        "오늘 예정된 발표/이벤트 위주로.\n"
        "- 각 이슈는 한 줄로 간결하게 (불릿 형태). 사실만 적고 추측·매매 권유는 금지.\n"
        "- 마지막 줄에 출처 URL을 1~2개 함께 표시.\n"
        "JSON이나 마크다운 헤더 없이 평문으로만 출력."
    )

    client = genai.Client(api_key=cfg.gemini_api_key)

    def _call(model_name: str) -> str:
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
            ),
        )
        text = (resp.text or "").strip()
        if not text:
            raise RuntimeError("empty issues summary")
        return text

    try:
        return call_with_fallback(_call, cfg.gemini_models)
    except Exception as e:
        logger.warning("AI issues summary failed: %s", e)
        return ""

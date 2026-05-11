"""Commands: /등록 /모니터링 /해제 + the daily-report job logic."""
from __future__ import annotations

import logging
import re
from datetime import datetime, time
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from handlers.message import _run_analysis  # reuse the analyze flow
from monitor.store import Watch, WatchStore
from services import fetcher, parser

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
DAILY_RE = re.compile(r"^매일\s+(\d{1,2}):(\d{2})$")
PERCENT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*%$")
NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")


# --- /등록 -------------------------------------------------------------

async def register(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /등록 <종목> <조건>
      <조건>:
        75000        → 목표가 (현재가 기준 자동으로 above/below 결정)
        3%           → 등락률 임계치 (절댓값)
        매일 09:00   → 정기 리포트
    """
    args = context.args
    if len(args) < 2:
        await update.message.reply_text(
            "사용법:\n"
            "/등록 <종목> <조건>\n\n"
            "예시:\n"
            "  /등록 삼성전자 75000\n"
            "  /등록 BTC 3%\n"
            "  /등록 AAPL 매일 09:00"
        )
        return

    ticker_text = args[0]
    rest = " ".join(args[1:]).strip()

    ticker = parser.parse(ticker_text)
    if ticker is None:
        await update.message.reply_text(f"❌ 종목을 찾지 못했습니다: {ticker_text}")
        return

    store: WatchStore = context.bot_data["store"]
    cfg = context.bot_data["config"]

    # 1) Daily report?
    m = DAILY_RE.match(rest)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh < 24 and 0 <= mm < 60):
            await update.message.reply_text("❌ 시간 형식이 올바르지 않습니다 (HH:MM)")
            return
        watch = store.add(
            {
                "type": "daily",
                "ticker_text": ticker_text,
                "time": f"{hh:02d}:{mm:02d}",
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
        _schedule_daily_job(context, watch, cfg.telegram_chat_id)
        await update.message.reply_text(
            f"✅ 정기 리포트 등록 #{watch.id}\n"
            f"종목: {ticker.display_name} ({ticker.symbol})\n"
            f"시각: 매일 {hh:02d}:{mm:02d} (KST)"
        )
        return

    # 2) Percent threshold?
    m = PERCENT_RE.match(rest)
    if m:
        pct = float(m.group(1))
        watch = store.add(
            {
                "type": "change",
                "ticker_text": ticker_text,
                "threshold_pct": pct,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
        await update.message.reply_text(
            f"✅ 급등락 알림 등록 #{watch.id}\n"
            f"종목: {ticker.display_name} ({ticker.symbol})\n"
            f"임계치: ±{pct:.1f}%"
        )
        return

    # 3) Price target?
    if NUMBER_RE.match(rest):
        target = float(rest)
        # Direction inferred from current price.
        try:
            quote = fetcher.fetch_quote(ticker)
            direction = "above" if target > quote.price else "below"
            current_str = (
                f"{quote.price:,.0f}" if quote.currency == "KRW" else f"{quote.price:,.2f}"
            )
        except Exception as e:
            logger.warning("Quote fetch failed during register: %s", e)
            await update.message.reply_text(
                "⚠️ 현재가 조회 실패 — 일단 'above'로 등록합니다."
            )
            direction = "above"
            current_str = "?"

        watch = store.add(
            {
                "type": "price",
                "ticker_text": ticker_text,
                "target": target,
                "direction": direction,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
        target_str = f"{target:,.0f}" if direction in ("above", "below") else str(target)
        await update.message.reply_text(
            f"✅ 목표가 알림 등록 #{watch.id}\n"
            f"종목: {ticker.display_name} ({ticker.symbol})\n"
            f"현재가: {current_str}\n"
            f"목표가: {target_str} ({'이상' if direction == 'above' else '이하'})"
        )
        return

    await update.message.reply_text(
        f"❌ 조건을 해석하지 못했습니다: {rest!r}\n"
        "예: 75000 / 3% / 매일 09:00"
    )


# --- /모니터링 ---------------------------------------------------------

async def list_watches(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    store: WatchStore = context.bot_data["store"]
    items = store.list_all()
    if not items:
        await update.message.reply_text("등록된 모니터링이 없습니다.")
        return

    lines = ["<b>📋 모니터링 목록</b>\n"]
    for w in items:
        lines.append(_format_watch(w))
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


def _format_watch(w: Watch) -> str:
    if w.type == "price":
        cmp = "≥" if w.direction == "above" else "≤"
        return f"#{w.id} 💰 {w.ticker_text} {cmp} {w.target:,.0f}"
    if w.type == "change":
        return f"#{w.id} 📊 {w.ticker_text} 급등락 ±{w.threshold_pct:.1f}%"
    if w.type == "daily":
        return f"#{w.id} 🕘 {w.ticker_text} 매일 {w.time}"
    return f"#{w.id} ?"


# --- /해제 -------------------------------------------------------------

async def unregister(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/해제 <id> | /해제 <ticker_text>"""
    if not context.args:
        await update.message.reply_text("사용법: /해제 <id> 또는 /해제 <종목>")
        return

    arg = context.args[0]
    store: WatchStore = context.bot_data["store"]

    if arg.isdigit():
        wid = int(arg)
        removed = store.remove(wid)
        if removed is None:
            await update.message.reply_text(f"#{wid} 항목을 찾지 못했습니다.")
            return
        _cancel_daily_job(context, removed)
        await update.message.reply_text(f"🗑 해제 완료: {_format_watch(removed)}")
        return

    removed_list = store.remove_by_ticker(arg)
    if not removed_list:
        await update.message.reply_text(f"'{arg}' 관련 모니터링이 없습니다.")
        return
    for r in removed_list:
        _cancel_daily_job(context, r)
    body = "\n".join(_format_watch(r) for r in removed_list)
    await update.message.reply_text(f"🗑 {len(removed_list)}건 해제\n{body}")


# --- Daily-report scheduling ------------------------------------------

def _daily_job_name(watch_id: int) -> str:
    return f"daily-{watch_id}"


def _schedule_daily_job(context, watch: Watch, chat_id: int) -> None:
    if not watch.time:
        return
    hh, mm = map(int, watch.time.split(":"))
    when = time(hh, mm, tzinfo=KST)
    context.job_queue.run_daily(
        callback=_send_daily_report,
        time=when,
        name=_daily_job_name(watch.id),
        data={"watch_id": watch.id, "chat_id": chat_id, "ticker_text": watch.ticker_text},
    )
    logger.info("Scheduled daily watch %s at %s", watch.id, watch.time)


def _cancel_daily_job(context, watch: Watch) -> None:
    if watch.type != "daily":
        return
    for job in context.job_queue.get_jobs_by_name(_daily_job_name(watch.id)):
        job.schedule_removal()


async def _send_daily_report(context: ContextTypes.DEFAULT_TYPE) -> None:
    data = context.job.data
    chat_id = data["chat_id"]
    ticker_text = data["ticker_text"]
    cfg = context.bot_data["config"]

    ticker = parser.parse(ticker_text)
    if ticker is None:
        await context.bot.send_message(chat_id, f"❌ 정기 리포트: 종목 해석 실패 — {ticker_text}")
        return

    await context.bot.send_message(
        chat_id, f"🕘 정기 리포트: {ticker.display_name} 분석 중..."
    )
    try:
        import asyncio
        result = await asyncio.to_thread(_run_analysis, ticker, cfg)
    except Exception as e:
        logger.exception("Daily report analysis failed")
        await context.bot.send_message(chat_id, f"❌ 분석 실패: {e}")
        return

    chart_path, quote_text, indicator_text, fundamentals_text, ai_text = result
    parts = [quote_text, indicator_text]
    if fundamentals_text:
        parts.append(fundamentals_text)
    caption = "\n\n".join(parts)
    try:
        with open(chart_path, "rb") as f:
            await context.bot.send_photo(
                chat_id=chat_id, photo=f, caption=caption, parse_mode=ParseMode.HTML
            )
    except Exception:
        with open(chart_path, "rb") as f:
            await context.bot.send_photo(chat_id=chat_id, photo=f)
        await context.bot.send_message(chat_id, caption)
    if ai_text:
        await context.bot.send_message(chat_id, ai_text)


def restore_daily_jobs(application, store: WatchStore, chat_id: int) -> None:
    """Called once at startup so persisted daily watches re-register."""
    for w in store.list_all():
        if w.type != "daily" or not w.time:
            continue
        hh, mm = map(int, w.time.split(":"))
        when = time(hh, mm, tzinfo=KST)
        application.job_queue.run_daily(
            callback=_send_daily_report,
            time=when,
            name=_daily_job_name(w.id),
            data={"watch_id": w.id, "chat_id": chat_id, "ticker_text": w.ticker_text},
        )
        logger.info("Restored daily watch %s at %s", w.id, w.time)

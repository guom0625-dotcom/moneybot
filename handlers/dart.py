"""/dart — manual disclosure check + scheduled morning digest.

Tracks: portfolio holdings + watch list (KRX only). DART corp_code mapping
is cached on disk; falls back to a fresh download if missing.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from handlers.portfolio import _cash_currency
from monitor.store import WatchStore
from services import dart, parser
from services.sheets import PortfolioSheet

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
DAILY_DART_TIME = "08:30"  # KST, before market open
JOB_NAME = "daily-dart"


# --- /dart command ----------------------------------------------------

async def dart_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = context.bot_data["config"]
    if not cfg.dart_api_key:
        await update.message.reply_text(
            "❌ DART API 키가 설정되지 않았습니다.\n"
            "https://opendart.fss.or.kr 에서 발급 후 .env 의 DART_API_KEY 에 입력하세요."
        )
        return

    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    store: WatchStore = context.bot_data["store"]

    args = context.args
    days_back = 1
    if args and args[0].isdigit():
        days_back = max(1, min(7, int(args[0])))

    status = await update.message.reply_text(
        f"🔎 DART 공시 조회 중... (최근 {days_back}일)"
    )

    try:
        text = await asyncio.to_thread(
            _build_dart_digest, cfg, sheet, store, days_back, manual=True
        )
    except Exception as e:
        logger.exception("Dart command failed")
        await status.edit_text(f"❌ 조회 실패: {type(e).__name__}: {e}")
        return

    await status.edit_text(text or "📭 해당 기간 공시가 없습니다.",
                          parse_mode=ParseMode.HTML, disable_web_page_preview=True)


# --- daily morning push ------------------------------------------------

async def daily_dart_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = context.bot_data["config"]
    if not cfg.dart_api_key:
        return
    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    store: WatchStore = context.bot_data["store"]

    try:
        # Cover yesterday + weekend (Monday morning catches Fri/Sat/Sun)
        days_back = _days_back_to_last_weekday()
        text = await asyncio.to_thread(
            _build_dart_digest, cfg, sheet, store, days_back, manual=False
        )
    except Exception:
        logger.exception("Daily DART digest failed")
        return

    if not text:
        return  # don't push empty

    try:
        await context.bot.send_message(
            cfg.telegram_chat_id, text,
            parse_mode=ParseMode.HTML, disable_web_page_preview=True,
        )
    except Exception:
        await context.bot.send_message(cfg.telegram_chat_id, text,
                                       disable_web_page_preview=True)


def schedule_daily_dart(application) -> None:
    try:
        hh, mm = map(int, DAILY_DART_TIME.split(":"))
    except Exception:
        return
    when = time(hh, mm, tzinfo=KST)
    application.job_queue.run_daily(
        callback=daily_dart_job, time=when, name=JOB_NAME,
    )
    logger.info("Daily DART digest scheduled at %s KST", DAILY_DART_TIME)


# --- core --------------------------------------------------------------

def _build_dart_digest(
    cfg, sheet: PortfolioSheet | None, store: WatchStore,
    days_back: int, manual: bool,
) -> str:
    tracked = _collect_tracked_codes(sheet, store)
    if not tracked:
        return "포트폴리오나 watch에 KRX 종목이 없습니다." if manual else ""

    cache_path = cfg.data_dir / "dart_corpcode.xml"
    code_map = dart.fetch_corp_code_map(cfg.dart_api_key, cache_path)
    # KRX 6-digit codes we actually care about (intersection)
    tracked_with_corp = {
        stock_code: name
        for stock_code, name in tracked.items()
        if stock_code in code_map
    }

    dates = _recent_dates(days_back)
    all_filings = []
    for d in dates:
        all_filings.extend(dart.list_filings_for_date(cfg.dart_api_key, d))

    relevant = dart.filter_filings_by_codes(all_filings, set(tracked_with_corp.keys()))
    if not relevant:
        return ""

    # Group by stock_code, sort each group by reception date desc
    by_code: dict[str, list[dart.Filing]] = {}
    for f in relevant:
        by_code.setdefault(f.stock_code or "", []).append(f)
    for items in by_code.values():
        items.sort(key=lambda x: x.rcept_dt, reverse=True)

    period_label = (
        f"{dates[-1][:4]}-{dates[-1][4:6]}-{dates[-1][6:]} ~ "
        f"{dates[0][:4]}-{dates[0][4:6]}-{dates[0][6:]}"
        if len(dates) > 1 else f"{dates[0][:4]}-{dates[0][4:6]}-{dates[0][6:]}"
    )
    header_emoji = "📰" if manual else "🔔"
    lines = [
        f"<b>{header_emoji} DART 공시 — {period_label}</b>",
        f"<i>보유 + watch 종목 중 {len(by_code)}개사 / {len(relevant)}건</i>\n",
    ]

    for code, items in sorted(by_code.items(), key=lambda kv: -len(kv[1])):
        name = tracked_with_corp.get(code, items[0].corp_name)
        lines.append(f"<b>📌 {name} ({code})</b>")
        for f in items:
            mark = "🚨" if f.is_high_impact else "•"
            date_short = f"{f.rcept_dt[4:6]}/{f.rcept_dt[6:]}"
            title = f.report_nm.replace("&", "&amp;")
            lines.append(f'  {mark} {date_short} <a href="{f.url}">{title}</a>')
        lines.append("")

    lines.append("<i>🚨=주요사항/지분/발행공시 (주가 영향 가능성 높음)</i>")
    return "\n".join(lines)


def _collect_tracked_codes(
    sheet: PortfolioSheet | None, store: WatchStore
) -> dict[str, str]:
    """Returns {stock_code: display_name} for KRX tickers in portfolio + watches."""
    out: dict[str, str] = {}

    # Portfolio
    if sheet is not None:
        try:
            positions = sheet.read_positions()
        except Exception as e:
            logger.warning("Failed to read positions for DART: %s", e)
            positions = []
        for p in positions:
            if _cash_currency(p.symbol_text) is not None:
                continue
            t = parser.parse(p.symbol_text)
            if t and t.market == "KRX":
                out[t.symbol] = t.display_name

    # Watches
    try:
        for w in store.list_all():
            t = parser.parse(w.ticker_text)
            if t and t.market == "KRX":
                out.setdefault(t.symbol, t.display_name)
    except Exception as e:
        logger.warning("Failed to read watches for DART: %s", e)

    return out


def _recent_dates(days_back: int) -> list[str]:
    """Return YYYYMMDD list, most recent first, going back days_back days."""
    today = datetime.now(KST).date()
    return [
        (today - timedelta(days=i)).strftime("%Y%m%d")
        for i in range(1, days_back + 1)
    ]


def _days_back_to_last_weekday() -> int:
    """Cover yesterday; on Monday extend back through the weekend."""
    today = datetime.now(KST).date()
    # Mon=0 ... Sun=6. After Mon morning, want Fri+Sat+Sun = 3 days.
    if today.weekday() == 0:
        return 3
    if today.weekday() == 6:  # Sunday: Sat+Fri
        return 2
    return 1

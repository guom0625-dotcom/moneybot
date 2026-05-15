"""/flows — 외국인/기관 매매 동향 (보유 종목 + 단일 종목 조회)."""
from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from handlers.portfolio import _cash_currency
from services import flows as flows_svc
from services import parser
from services.sheets import PortfolioSheet

logger = logging.getLogger(__name__)


async def flows_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args

    if args:
        await _flows_for_ticker(update, args[0])
        return

    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    if sheet is None:
        await update.message.reply_text(
            "사용법: /flows <종목>  — 특정 종목의 최근 10일 외국인/기관 매매\n"
            "포트폴리오를 설정하면 인자 없이 /flows 만 입력해도 보유 KRX 종목 전체 요약."
        )
        return

    await _flows_for_portfolio(update, sheet)


async def _flows_for_ticker(update: Update, raw: str) -> None:
    ticker = parser.parse(raw)
    if ticker is None or ticker.market != "KRX":
        await update.message.reply_text(
            f"❌ KRX 종목이 아닙니다: {raw}\n"
            "외국인/기관 매매 데이터는 한국 주식만 지원됩니다."
        )
        return

    status = await update.message.reply_text(f"📊 {ticker.display_name} 매매 동향 조회 중...")

    try:
        days = await asyncio.to_thread(flows_svc.fetch_flows, ticker.symbol, 10)
    except Exception as e:
        logger.exception("Per-ticker flows failed")
        await status.edit_text(f"❌ 조회 실패: {type(e).__name__}: {e}")
        return

    if not days:
        await status.edit_text(f"⚠️ {ticker.display_name} 데이터를 가져올 수 없습니다.")
        return

    lines = [f"<b>📊 {ticker.display_name} ({ticker.symbol}) 외국인/기관 매매</b>\n"]
    inst_total = sum(d.inst_net_value for d in days)
    foreign_total = sum(d.foreign_net_value for d in days)
    lines.append(f"<i>최근 {len(days)}일 누계</i>")
    lines.append(f"  외국인: {_fmt_eok(foreign_total)}")
    lines.append(f"  기관:   {_fmt_eok(inst_total)}\n")

    lines.append("<b>일자별</b>")
    for d in days:
        lines.append(
            f"{d.date[5:]} 종가 {d.close:,}원\n"
            f"   외인 {_fmt_eok(d.foreign_net_value)}  ·  기관 {_fmt_eok(d.inst_net_value)}"
        )

    await status.edit_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def _flows_for_portfolio(update: Update, sheet: PortfolioSheet) -> None:
    status = await update.message.reply_text("📊 보유 KRX 종목 매매 동향 조회 중...")

    try:
        result = await asyncio.to_thread(_run_portfolio, sheet)
    except Exception as e:
        logger.exception("Portfolio flows failed")
        await status.edit_text(f"❌ 조회 실패: {type(e).__name__}: {e}")
        return

    if not result:
        await status.edit_text("보유 KRX 종목이 없거나 데이터를 가져오지 못했습니다.")
        return

    await status.edit_text(result, parse_mode=ParseMode.HTML)


def _run_portfolio(sheet: PortfolioSheet) -> str:
    positions = sheet.read_positions()
    rows: list[tuple[str, str, "flows_svc.FlowDay"]] = []
    date: str | None = None

    for p in positions:
        if _cash_currency(p.symbol_text) is not None:
            continue
        ticker = parser.parse(p.symbol_text)
        if ticker is None or ticker.market != "KRX":
            continue
        days = flows_svc.fetch_flows(ticker.symbol, 1)
        if not days:
            continue
        d = days[0]
        rows.append((ticker.display_name, ticker.symbol, d))
        date = date or d.date

    if not rows:
        return ""

    # Sort by foreign net value descending (biggest net buy first).
    rows.sort(key=lambda r: -r[2].foreign_net_value)

    lines = [f"<b>📊 보유 KRX 외국인/기관 매매 ({date})</b>\n"]
    for name, code, d in rows:
        f_eok = _fmt_eok(d.foreign_net_value)
        i_eok = _fmt_eok(d.inst_net_value)
        emoji = "🟢" if d.foreign_net_value > 0 else "🔴"
        lines.append(
            f"{emoji} <b>{name}</b> ({code})\n"
            f"   외인 {f_eok}  ·  기관 {i_eok}"
        )

    lines.append("\n<i>금액은 종가×순매매수량 추정치 (1일 기준)</i>")
    lines.append("\n특정 종목 상세는 /flows &lt;종목&gt;")
    return "\n".join(lines)


def _fmt_eok(value_krw: int) -> str:
    """Format KRW value as 억/조원 with sign."""
    eok = value_krw / 100_000_000
    if abs(eok) >= 10_000:
        return f"{eok / 10_000:+,.2f}조"
    if abs(eok) >= 1:
        return f"{eok:+,.0f}억"
    return f"{value_krw:+,}원"

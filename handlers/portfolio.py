"""Portfolio commands backed by Google Sheets.

  /portfolio              — read sheet, refresh quotes, show summary
  /buy <ticker> <qty> [price]  — add or merge with weighted-avg cost basis
  /sell <ticker> <qty>    — reduce or remove
  /refresh                — alias for /portfolio (just refresh)
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from services import fetcher, parser
from services.sheets import PortfolioSheet, Position

logger = logging.getLogger(__name__)


# --- /portfolio --------------------------------------------------------

async def portfolio_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    sheet = _get_sheet(context)
    if sheet is None:
        await update.message.reply_text(
            "❌ 포트폴리오가 설정되지 않았습니다.\n"
            ".env에 SPREADSHEET_ID와 GOOGLE_SHEETS_CREDENTIALS_PATH를 설정해주세요."
        )
        return

    status = await update.message.reply_text("📂 포트폴리오 조회 중...")

    try:
        result = await asyncio.to_thread(_refresh_and_summarize, sheet)
    except Exception as e:
        logger.exception("Portfolio refresh failed")
        await status.edit_text(f"❌ 실패: {type(e).__name__}: {e}")
        return

    summary, _ = result
    if not summary:
        await status.edit_text(
            "포트폴리오가 비어있습니다.\n"
            "/buy <종목> <수량> [<가격>] 으로 추가하거나, "
            "스프레드시트에서 직접 입력해주세요."
        )
        return

    await status.edit_text(summary, parse_mode=ParseMode.HTML)


def _refresh_and_summarize(sheet: PortfolioSheet) -> tuple[str, list[Position]]:
    positions = sheet.read_positions()
    if not positions:
        return "", []

    # Resolve ticker + fetch quote per position
    for p in positions:
        ticker = parser.parse(p.symbol_text)
        if ticker is None:
            logger.warning("Could not resolve symbol: %s", p.symbol_text)
            continue
        try:
            q = fetcher.fetch_quote(ticker)
        except Exception as e:
            logger.warning("Quote failed for %s: %s", p.symbol_text, e)
            continue
        p.currency = q.currency
        p.current_price = q.price
        p.value = q.price * p.quantity
        p.pnl = (q.price - p.avg_price) * p.quantity
        p.pnl_pct = ((q.price - p.avg_price) / p.avg_price * 100) if p.avg_price else None

    # Push back to sheet (best effort)
    try:
        sheet.update_quotes(positions)
    except Exception:
        logger.exception("Sheet write failed (continuing)")

    return _build_summary(positions), positions


def _build_summary(positions: list[Position]) -> str:
    lines = ["<b>📂 포트폴리오</b>\n"]

    by_ccy: dict[str, list[Position]] = defaultdict(list)
    unresolved: list[Position] = []
    for p in positions:
        if p.currency is None or p.current_price is None:
            unresolved.append(p)
        else:
            by_ccy[p.currency].append(p)

    for ccy in sorted(by_ccy.keys()):
        items = by_ccy[ccy]
        lines.append(f"\n<b>━━━ {ccy} ━━━</b>")
        total_value = sum(p.value or 0 for p in items)
        total_cost = sum(p.avg_price * p.quantity for p in items)
        total_pnl = total_value - total_cost
        total_pct = (total_pnl / total_cost * 100) if total_cost else 0

        for p in items:
            arrow = "📈" if (p.pnl or 0) >= 0 else "📉"
            qty_fmt = _fmt_qty(p.quantity)
            cur_fmt = _fmt_price(p.current_price, ccy)
            pnl_fmt = _fmt_price(abs(p.pnl or 0), ccy)
            sign = "+" if (p.pnl or 0) >= 0 else "-"
            lines.append(
                f"{arrow} <b>{p.symbol_text}</b> × {qty_fmt}\n"
                f"   현재가 {cur_fmt}  ({sign}{pnl_fmt}, {p.pnl_pct:+.2f}%)"
            )

        lines.append(
            f"\n  💰 합계 {_fmt_price(total_value, ccy)}  "
            f"({'+' if total_pnl >= 0 else '-'}{_fmt_price(abs(total_pnl), ccy)}, {total_pct:+.2f}%)"
        )

    if unresolved:
        lines.append("\n<b>⚠️ 시세 조회 실패</b>")
        for p in unresolved:
            lines.append(f"• {p.symbol_text}")

    return "\n".join(lines)


def _fmt_price(v: float, ccy: str) -> str:
    if ccy == "KRW":
        return f"{v:,.0f} KRW"
    return f"{v:,.2f} {ccy}"


def _fmt_qty(v: float) -> str:
    if v == int(v):
        return f"{int(v):,}주"
    return f"{v:,.4f}".rstrip("0").rstrip(".")


# --- /buy --------------------------------------------------------------

async def buy_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/buy <symbol> <qty> [<price>]"""
    sheet = _get_sheet(context)
    if sheet is None:
        await update.message.reply_text("❌ 포트폴리오가 설정되지 않았습니다.")
        return

    if len(context.args) < 2:
        await update.message.reply_text(
            "사용법: /buy <종목> <수량> [<가격>]\n"
            "가격 생략 시 현재가로 매수합니다.\n"
            "예: /buy 삼성전자 10 72000"
        )
        return

    symbol_text = context.args[0]
    try:
        qty = float(context.args[1].replace(",", ""))
    except ValueError:
        await update.message.reply_text(f"❌ 수량을 숫자로 입력해주세요: {context.args[1]}")
        return

    price: float | None = None
    if len(context.args) >= 3:
        try:
            price = float(context.args[2].replace(",", ""))
        except ValueError:
            await update.message.reply_text(f"❌ 가격을 숫자로 입력해주세요: {context.args[2]}")
            return

    ticker = parser.parse(symbol_text)
    if ticker is None:
        await update.message.reply_text(f"❌ 종목을 찾지 못했습니다: {symbol_text}")
        return

    if price is None:
        try:
            price = fetcher.fetch_quote(ticker).price
        except Exception as e:
            await update.message.reply_text(f"❌ 현재가 조회 실패: {e}")
            return

    # Use canonical display name as the key in the sheet so future refreshes resolve.
    canonical = ticker.display_name

    try:
        await asyncio.to_thread(_buy_in_sheet, sheet, canonical, qty, price)
    except Exception as e:
        logger.exception("Buy failed")
        await update.message.reply_text(f"❌ 시트 업데이트 실패: {e}")
        return

    await update.message.reply_text(
        f"✅ 매수 기록\n"
        f"종목: {canonical} ({ticker.symbol})\n"
        f"수량: {_fmt_qty(qty)} @ {price:,.2f}\n"
        f"\n/portfolio 로 전체 확인"
    )


def _buy_in_sheet(sheet: PortfolioSheet, symbol: str, add_qty: float, price: float) -> None:
    positions = sheet.read_positions()
    existing = next((p for p in positions if p.symbol_text == symbol), None)
    if existing is None:
        sheet.upsert_position(symbol, add_qty, price)
        return
    new_qty = existing.quantity + add_qty
    new_avg = (
        (existing.quantity * existing.avg_price + add_qty * price) / new_qty
        if new_qty > 0
        else price
    )
    sheet.upsert_position(symbol, new_qty, new_avg)


# --- /sell -------------------------------------------------------------

async def sell_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/sell <symbol> <qty>"""
    sheet = _get_sheet(context)
    if sheet is None:
        await update.message.reply_text("❌ 포트폴리오가 설정되지 않았습니다.")
        return

    if len(context.args) < 2:
        await update.message.reply_text(
            "사용법: /sell <종목> <수량>\n예: /sell 삼성전자 5"
        )
        return

    symbol_text = context.args[0]
    try:
        qty = float(context.args[1].replace(",", ""))
    except ValueError:
        await update.message.reply_text(f"❌ 수량을 숫자로 입력해주세요: {context.args[1]}")
        return

    ticker = parser.parse(symbol_text)
    canonical = ticker.display_name if ticker else symbol_text

    try:
        result = await asyncio.to_thread(_sell_in_sheet, sheet, canonical, symbol_text, qty)
    except Exception as e:
        logger.exception("Sell failed")
        await update.message.reply_text(f"❌ 시트 업데이트 실패: {e}")
        return

    if result == "not_found":
        await update.message.reply_text(f"❌ 포트폴리오에 없는 종목: {symbol_text}")
        return
    if result == "removed":
        await update.message.reply_text(f"✅ {canonical} 전량 매도 — 포트폴리오에서 제거")
    else:
        new_qty, new_avg = result
        await update.message.reply_text(
            f"✅ 매도 완료\n종목: {canonical}\n"
            f"남은 수량: {_fmt_qty(new_qty)} @ 평단 {new_avg:,.2f}"
        )


def _sell_in_sheet(sheet: PortfolioSheet, canonical: str, raw: str, sell_qty: float):
    positions = sheet.read_positions()
    existing = next(
        (p for p in positions if p.symbol_text in (canonical, raw)), None
    )
    if existing is None:
        return "not_found"
    new_qty = existing.quantity - sell_qty
    if new_qty <= 0:
        sheet.delete_row(existing.row)
        return "removed"
    sheet.upsert_position(existing.symbol_text, new_qty, existing.avg_price)
    return (new_qty, existing.avg_price)


# --- shared ------------------------------------------------------------

def _get_sheet(context) -> PortfolioSheet | None:
    return context.bot_data.get("portfolio_sheet")

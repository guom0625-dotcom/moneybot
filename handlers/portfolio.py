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
from services.format import fmt_money
from services.sheets import PortfolioSheet, Position

logger = logging.getLogger(__name__)


# --- Cash recognition --------------------------------------------------
# These symbol values are treated as cash positions (no quote fetch,
# value = quantity, no PnL). The canonical sheet symbol is
# "예수금(KRW)" or "예수금(USD)" so it survives a refresh.

CASH_CURRENCY_ALIASES: dict[str, str] = {
    "KRW": "KRW", "krw": "KRW", "원": "KRW", "원화": "KRW",
    "USD": "USD", "usd": "USD", "달러": "USD", "외화": "USD",
    "예수금": "KRW", "현금": "KRW", "cash": "KRW", "CASH": "KRW",
    "예수금(KRW)": "KRW",
    "예수금(USD)": "USD",
    "현금(KRW)": "KRW",
    "현금(USD)": "USD",
}


def _cash_currency(symbol_text: str) -> str | None:
    return CASH_CURRENCY_ALIASES.get(symbol_text.strip())


def _cash_label(currency: str) -> str:
    return f"예수금({currency})"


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

    for p in positions:
        cash_ccy = _cash_currency(p.symbol_text)
        if cash_ccy is not None:
            # Cash row — treat quantity as the cash amount itself.
            p.currency = cash_ccy
            p.current_price = 1.0
            p.value = p.quantity
            p.pnl = 0.0
            p.pnl_pct = 0.0
            continue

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
        stocks = [p for p in items if _cash_currency(p.symbol_text) is None]
        cash_items = [p for p in items if _cash_currency(p.symbol_text) is not None]

        lines.append(f"\n<b>━━━ {ccy} ━━━</b>")

        for p in stocks:
            arrow = "📈" if (p.pnl or 0) >= 0 else "📉"
            qty_fmt = _fmt_qty(p.quantity)
            cur_fmt = _fmt_price(p.current_price, ccy)
            pnl_fmt = _fmt_price(abs(p.pnl or 0), ccy)
            sign = "+" if (p.pnl or 0) >= 0 else "-"
            pct_str = f"{p.pnl_pct:+.2f}%" if p.pnl_pct is not None else "평단 미입력"
            lines.append(
                f"{arrow} <b>{p.symbol_text}</b> × {qty_fmt}\n"
                f"   현재가 {cur_fmt}  ({sign}{pnl_fmt}, {pct_str})"
            )

        for p in cash_items:
            lines.append(f"💵 <b>{p.symbol_text}</b>  {_fmt_price(p.value or 0, ccy)}")

        stock_value = sum(p.value or 0 for p in stocks)
        stock_cost = sum(p.avg_price * p.quantity for p in stocks)
        stock_pnl = stock_value - stock_cost
        stock_pct = (stock_pnl / stock_cost * 100) if stock_cost else 0
        cash_value = sum(p.value or 0 for p in cash_items)

        if stocks:
            sign = "+" if stock_pnl >= 0 else "-"
            lines.append(
                f"\n  📊 종목 합계 {_fmt_price(stock_value, ccy)}  "
                f"({sign}{_fmt_price(abs(stock_pnl), ccy)}, {stock_pct:+.2f}%)"
            )
        if cash_items:
            lines.append(f"  💵 예수금     {_fmt_price(cash_value, ccy)}")
        if stocks and cash_items:
            lines.append(f"  💰 순자산     {_fmt_price(stock_value + cash_value, ccy)}")

    if unresolved:
        lines.append("\n<b>⚠️ 시세 조회 실패</b>")
        for p in unresolved:
            lines.append(f"• {p.symbol_text}")

    return "\n".join(lines)


def _fmt_price(v: float, ccy: str) -> str:
    return f"{fmt_money(v, ccy)} {ccy}"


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

    ccy = "USD" if ticker.market == "US" else "KRW"
    await update.message.reply_text(
        f"✅ 매수 기록\n"
        f"종목: {canonical} ({ticker.symbol})\n"
        f"수량: {_fmt_qty(qty)} @ {fmt_money(price, ccy)} {ccy}\n"
        f"\n/pf 로 전체 확인"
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
        ccy = "USD" if ticker and ticker.market == "US" else "KRW"
        await update.message.reply_text(
            f"✅ 매도 완료\n종목: {canonical}\n"
            f"남은 수량: {_fmt_qty(new_qty)} @ 평단 {fmt_money(new_avg, ccy)} {ccy}"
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


# --- /cash -------------------------------------------------------------

async def cash_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /cash <amount>            → KRW 예수금을 amount로 설정
    /cash KRW <amount>        → KRW 예수금
    /cash USD <amount>        → USD 예수금
    /cash KRW 0               → KRW 예수금 삭제
    """
    sheet = _get_sheet(context)
    if sheet is None:
        await update.message.reply_text("❌ 포트폴리오가 설정되지 않았습니다.")
        return

    args = context.args
    if not args:
        await update.message.reply_text(
            "사용법:\n"
            "  /cash <금액>             → KRW 예수금 설정\n"
            "  /cash KRW <금액>          → KRW 예수금\n"
            "  /cash USD <금액>          → USD 예수금\n"
            "  /cash KRW 0               → 예수금 삭제\n\n"
            "예: /cash 1000000  (KRW 100만원)\n"
            "예: /cash USD 500"
        )
        return

    # Parse args: optional currency + amount
    currency = "KRW"
    amount_str = args[0]
    if len(args) >= 2:
        ccy_alias = _cash_currency(args[0])
        if ccy_alias:
            currency = ccy_alias
            amount_str = args[1]

    try:
        amount = float(amount_str.replace(",", ""))
    except ValueError:
        await update.message.reply_text(f"❌ 금액을 숫자로 입력해주세요: {amount_str}")
        return

    canonical = _cash_label(currency)

    try:
        await asyncio.to_thread(_cash_in_sheet, sheet, canonical, amount)
    except Exception as e:
        logger.exception("Cash update failed")
        await update.message.reply_text(f"❌ 시트 업데이트 실패: {e}")
        return

    if amount == 0:
        await update.message.reply_text(f"🗑 {canonical} 삭제 완료")
    else:
        await update.message.reply_text(
            f"💵 {canonical} = {_fmt_price(amount, currency)}\n\n/pf 로 확인"
        )


def _cash_in_sheet(sheet: PortfolioSheet, canonical: str, amount: float) -> None:
    """Set or remove a cash row by absolute value (not merge)."""
    positions = sheet.read_positions()
    existing = next((p for p in positions if p.symbol_text == canonical), None)
    if amount == 0:
        if existing:
            sheet.delete_row(existing.row)
        return
    sheet.upsert_position(canonical, amount, 1.0)


# --- shared ------------------------------------------------------------

def _get_sheet(context) -> PortfolioSheet | None:
    return context.bot_data.get("portfolio_sheet")

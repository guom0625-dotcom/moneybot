"""Photo handler — extract portfolio holdings from screenshots and import them.

Flow:
  1. User sends a photo of their brokerage/exchange app.
  2. We download it, send to Gemini vision with a structured schema.
  3. Show extracted positions as a preview with [확정 등록] / [취소] buttons.
  4. On 확정: write each position into the Google Sheets portfolio.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from handlers.portfolio import _buy_in_sheet, _cash_currency, _cash_label
from services import parser, vision
from services.sheets import PortfolioSheet

logger = logging.getLogger(__name__)


PENDING_KEY = "pending_import"
CB_REPLACE = "import:replace"
CB_MERGE = "import:merge"
CB_CANCEL = "import:cancel"

# Fund / cash-equivalent detection — used when the Gemini prompt fails to
# classify them as cash and they come through as regular stock symbols.
# Match is case-insensitive, whitespace-insensitive.
_FUND_AS_CASH_PATTERNS = (
    "MMF",
    "머니마켓",
    "단기금융",
    "CMA",
    "RP",          # 환매조건부채권 (브로커 현금성)
    "종류형",       # "삼성신종종류형MMF" 등 MMF의 통칭에 자주 등장
)


def _is_fund_as_cash(symbol: str) -> bool:
    norm = re.sub(r"\s+", "", symbol).upper()
    return any(pat.upper() in norm for pat in _FUND_AS_CASH_PATTERNS)


# Gemini is unreliable about whether to multiply MMF 좌수 by NAV (~1000):
#   - sometimes returns 좌수 × NAV (1000× too large)
#   - sometimes returns 좌수 only (1000× too small)
# Realistic individual MMF balances live in the 1M ~ 1B KRW range, so we
# treat anything outside that band as off-by-1000 and correct accordingly.
_MMF_MIN_PLAUSIBLE_KRW = 1_000_000           # 1백만원
_MMF_MAX_PLAUSIBLE_KRW = 1_000_000_000       # 10억원


def _correct_mmf_quantity(quantity: float, currency: str) -> float:
    """Two-sided correction for MMF/펀드 entries — only call when the symbol
    is definitely a fund. Plain 예수금 should not get the lower-bound bump
    (a user can genuinely have only a few thousand won in cash)."""
    if currency != "KRW" or quantity <= 0:
        return quantity
    if quantity > _MMF_MAX_PLAUSIBLE_KRW:
        return round(quantity / 1000)
    if quantity < _MMF_MIN_PLAUSIBLE_KRW:
        return round(quantity * 1000)
    return quantity


def _correct_cash_quantity(quantity: float, currency: str) -> float:
    """One-sided correction for symbols Gemini classified as plain 예수금.
    Only catches the obviously-multiplied case (>1B KRW); leaves small
    legitimate cash balances alone."""
    if currency == "KRW" and quantity > _MMF_MAX_PLAUSIBLE_KRW:
        return round(quantity / 1000)
    return quantity


def _derive_avg_price(p) -> tuple[float, bool]:
    """Try to recover a sensible avg_price when Gemini misread the column.
    Common failure: avg_price ≈ current_price (Gemini grabbed 현재가 칼럼).
    If we have current_price + return_pct, derive: avg = current / (1+r/100).
    Returns (avg_price, was_derived).
    """
    avg = p.avg_price
    cur = p.current_price
    rp = p.return_pct

    # If the original value is missing or implausibly close to current_price,
    # try to derive from return %.
    needs_fix = (
        avg <= 0
        or (cur is not None and cur > 0 and abs(avg - cur) / cur < 0.005)
    )
    if needs_fix and cur is not None and cur > 0 and rp is not None and rp > -100:
        derived = cur / (1 + rp / 100.0)
        if derived > 0:
            return derived, True
    return avg, False


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = context.bot_data["config"]
    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    if sheet is None:
        await update.message.reply_text(
            "❌ 포트폴리오 시트가 설정되지 않아 스크린샷을 처리할 수 없습니다.\n"
            ".env에 SPREADSHEET_ID + 서비스 계정을 설정해주세요."
        )
        return

    status = await update.message.reply_text("🔍 스크린샷에서 보유 종목 추출 중...")

    # Download highest-resolution version
    photo = update.message.photo[-1]
    try:
        tg_file = await photo.get_file()
        buf = io.BytesIO()
        await tg_file.download_to_memory(out=buf)
        image_bytes = buf.getvalue()
    except Exception as e:
        logger.exception("Photo download failed")
        await status.edit_text(f"❌ 이미지 다운로드 실패: {e}")
        return

    try:
        positions = await asyncio.to_thread(
            vision.extract_positions,
            image_bytes,
            "image/jpeg",
            cfg.gemini_api_key,
            cfg.gemini_models,
        )
    except Exception as e:
        logger.exception("Vision extraction failed")
        await status.edit_text(f"❌ AI 추출 실패: {type(e).__name__}: {e}")
        return

    if not positions:
        await status.edit_text(
            "🤔 종목을 추출하지 못했습니다.\n"
            "팁: 종목명·수량·평균단가가 함께 보이는 화면이어야 합니다."
        )
        return

    # Resolve each symbol via parser to canonical name; recognise cash separately.
    resolved: list[dict] = []
    for p in positions:
        cash_ccy = _cash_currency(p.symbol)
        if cash_ccy is not None:
            qty = _correct_cash_quantity(p.quantity, cash_ccy)
            resolved.append(
                {
                    "raw": p.symbol,
                    "canonical": _cash_label(cash_ccy),
                    "code": "CASH",
                    "quantity": qty,
                    "avg_price": 1.0,
                    "currency": cash_ccy,
                    "found": True,
                    "is_cash": True,
                }
            )
            continue

        # Fallback: Gemini sometimes returns MMF/CMA/RP funds as regular
        # stock entries instead of cash. For these, the displayed 보유수량
        # is already the KRW balance — ignore avg_price/current price.
        if _is_fund_as_cash(p.symbol):
            ccy = p.currency or "KRW"
            qty = _correct_mmf_quantity(p.quantity, ccy)
            resolved.append(
                {
                    "raw": p.symbol,
                    "canonical": _cash_label(ccy),
                    "code": "CASH",
                    "quantity": qty,
                    "avg_price": 1.0,
                    "currency": ccy,
                    "found": True,
                    "is_cash": True,
                }
            )
            continue

        ticker = parser.parse(p.symbol)
        canonical = ticker.display_name if ticker else p.symbol
        avg_price, derived = _derive_avg_price(p)
        resolved.append(
            {
                "raw": p.symbol,
                "canonical": canonical,
                "code": ticker.symbol if ticker else None,
                "quantity": p.quantity,
                "avg_price": avg_price,
                "currency": p.currency,
                "found": ticker is not None,
                "is_cash": False,
                "avg_derived": derived,
            }
        )

    # Aggregate cash entries per currency (MMF from multiple accounts often
    # comes through as separate rows even though the prompt asks for merging).
    # Also aggregate same-stock duplicates (a holding split across accounts)
    # so REPLACE mode doesn't have its second upsert overwrite the first.
    resolved = _aggregate_cash(resolved)
    resolved = _aggregate_stocks(resolved)

    context.user_data[PENDING_KEY] = resolved

    preview = _build_preview(resolved)
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 전체 교체", callback_data=CB_REPLACE),
                InlineKeyboardButton("➕ 누적", callback_data=CB_MERGE),
            ],
            [InlineKeyboardButton("❌ 취소", callback_data=CB_CANCEL)],
        ]
    )
    await status.edit_text(preview, reply_markup=keyboard, parse_mode=ParseMode.HTML)


def _aggregate_cash(items: list[dict]) -> list[dict]:
    """Sum all cash entries for the same currency into one row."""
    out: list[dict] = []
    cash_totals: dict[str, float] = {}
    for it in items:
        if it.get("is_cash"):
            cash_totals[it["currency"]] = cash_totals.get(it["currency"], 0.0) + float(
                it["quantity"]
            )
        else:
            out.append(it)
    for ccy, total in cash_totals.items():
        out.append(
            {
                "raw": _cash_label(ccy),
                "canonical": _cash_label(ccy),
                "code": "CASH",
                "quantity": total,
                "avg_price": 1.0,
                "currency": ccy,
                "found": True,
                "is_cash": True,
            }
        )
    return out


def _aggregate_stocks(items: list[dict]) -> list[dict]:
    """Merge duplicate stock rows (same canonical name) into one with
    weighted-average cost basis. Failed-to-resolve rows are kept separate
    (canonical might still collide but we can't reliably merge unknown items)."""
    out: list[dict] = []
    by_canonical: dict[str, dict] = {}
    for it in items:
        if it.get("is_cash") or not it.get("found"):
            out.append(it)
            continue
        key = it["canonical"]
        existing = by_canonical.get(key)
        if existing is None:
            by_canonical[key] = dict(it)
            continue
        new_qty = existing["quantity"] + it["quantity"]
        if new_qty > 0:
            new_avg = (
                existing["quantity"] * existing["avg_price"]
                + it["quantity"] * it["avg_price"]
            ) / new_qty
        else:
            new_avg = it["avg_price"]
        existing["quantity"] = new_qty
        existing["avg_price"] = new_avg
    out.extend(by_canonical.values())
    return out


def _fmt_amount(value: float, currency: str | None) -> str:
    """No decimals for KRW; 2 decimals for other currencies / unknown."""
    if currency == "KRW":
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def _build_preview(items: list[dict]) -> str:
    lines = [f"📥 추출 결과 ({len(items)}건)\n"]
    for it in items:
        marker = "✓" if it["found"] else "⚠️"
        name = it["canonical"]
        if it["found"] and it["raw"] != it["canonical"] and not it.get("is_cash"):
            name = f"{it['canonical']} (입력: {it['raw']})"
        elif not it["found"]:
            name = f"{it['raw']} (종목 인식 실패)"
        cur = it["currency"] or "?"
        qty = it["quantity"]
        qty_fmt = f"{int(qty):,}" if qty == int(qty) else f"{qty:g}"
        if it.get("is_cash"):
            lines.append(
                f"{marker} 💵 {name}\n"
                f"     평가금액 {_fmt_amount(qty, cur)} {cur}"
            )
        else:
            avg_str = _fmt_amount(it['avg_price'], cur)
            avg_note = ""
            if it.get("avg_derived"):
                avg_note = " (수익률에서 역산)"
            elif it["avg_price"] <= 0:
                avg_note = "  ⚠️ 평단 미인식"
            lines.append(
                f"{marker} {name}\n"
                f"     수량 {qty_fmt}  ·  평단 {avg_str} {cur}{avg_note}"
            )
    lines.append(
        "\n등록 방식 선택:\n"
        "🔄 <b>전체 교체</b> — 시트 기존 항목 모두 삭제 후 위 데이터로 교체 (현재 잔고 스냅샷)\n"
        "➕ <b>누적</b> — 기존 보유분에 가중평균 합산 (분할 매수 기록)"
    )
    return "\n".join(lines)


async def merge_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Add to existing positions with weighted-average cost basis."""
    await _commit_import(update, context, replace=False)


async def replace_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Wipe sheet, then write new positions as-is (snapshot mode)."""
    await _commit_import(update, context, replace=True)


async def cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    context.user_data.pop(PENDING_KEY, None)
    await query.edit_message_text("취소했습니다.")


async def _commit_import(
    update: Update, context: ContextTypes.DEFAULT_TYPE, replace: bool
) -> None:
    query = update.callback_query
    await query.answer()

    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    pending = context.user_data.pop(PENDING_KEY, None)

    if pending is None:
        await query.edit_message_text("⚠️ 만료된 미리보기입니다. 스크린샷을 다시 보내주세요.")
        return
    if sheet is None:
        await query.edit_message_text("❌ 시트가 설정되지 않았습니다.")
        return

    successes: list[str] = []
    failures: list[str] = []

    def _do_writes():
        if replace:
            sheet.clear_all_data()
        for it in pending:
            if not it["found"]:
                failures.append(f"{it['raw']} (종목 인식 실패)")
                continue
            try:
                if replace:
                    sheet.upsert_position(
                        it["canonical"],
                        float(it["quantity"]),
                        float(it["avg_price"]),
                    )
                else:
                    _buy_in_sheet(
                        sheet,
                        it["canonical"],
                        float(it["quantity"]),
                        float(it["avg_price"]),
                    )
                successes.append(it["canonical"])
            except Exception as e:
                logger.exception("Sheet write failed for %s", it["canonical"])
                failures.append(f"{it['canonical']} ({type(e).__name__})")

    try:
        await asyncio.to_thread(_do_writes)
    except Exception as e:
        await query.edit_message_text(f"❌ 시트 쓰기 실패: {e}")
        return

    mode_label = "🔄 전체 교체" if replace else "➕ 누적"
    body_lines = [f"{mode_label} — {len(successes)}건 등록"]
    if successes:
        body_lines.append("• " + "\n• ".join(successes))
    if failures:
        body_lines.append(f"\n⚠️ 실패 {len(failures)}건")
        body_lines.append("• " + "\n• ".join(failures))
    body_lines.append("\n/pf 로 확인")
    await query.edit_message_text("\n".join(body_lines))

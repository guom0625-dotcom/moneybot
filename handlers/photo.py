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

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from handlers.portfolio import _buy_in_sheet
from services import parser, vision
from services.sheets import PortfolioSheet

logger = logging.getLogger(__name__)


PENDING_KEY = "pending_import"
CB_REPLACE = "import:replace"
CB_MERGE = "import:merge"
CB_CANCEL = "import:cancel"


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

    # Resolve each symbol via parser to canonical name (avoid Sheet inconsistency)
    resolved: list[dict] = []
    for p in positions:
        ticker = parser.parse(p.symbol)
        canonical = ticker.display_name if ticker else p.symbol
        resolved.append(
            {
                "raw": p.symbol,
                "canonical": canonical,
                "code": ticker.symbol if ticker else None,
                "quantity": p.quantity,
                "avg_price": p.avg_price,
                "currency": p.currency,
                "found": ticker is not None,
            }
        )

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


def _build_preview(items: list[dict]) -> str:
    lines = [f"📥 추출 결과 ({len(items)}건)\n"]
    for it in items:
        marker = "✓" if it["found"] else "⚠️"
        name = it["canonical"]
        if it["found"] and it["raw"] != it["canonical"]:
            name = f"{it['canonical']} (입력: {it['raw']})"
        elif not it["found"]:
            name = f"{it['raw']} (종목 인식 실패)"
        cur = it["currency"] or "?"
        qty = it["quantity"]
        qty_fmt = f"{int(qty):,}" if qty == int(qty) else f"{qty:g}"
        lines.append(
            f"{marker} {name}\n"
            f"     수량 {qty_fmt}  ·  평단 {it['avg_price']:,.2f} {cur}"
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

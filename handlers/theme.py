"""/theme — list themes or show status of stocks in a theme."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from services import fetcher, parser, themes
from services.format import fmt_money

logger = logging.getLogger(__name__)


@dataclass
class _Row:
    name: str
    symbol: str
    price: float | None
    change_pct: float | None
    currency: str
    error: str | None = None


async def theme_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(_theme_index(), parse_mode=ParseMode.HTML)
        return

    key = context.args[0].lower().strip()
    theme = themes.get_theme(key)
    if theme is None:
        await update.message.reply_text(
            f"❌ '{key}' 테마를 찾지 못했습니다.\n\n" + _theme_index(),
            parse_mode=ParseMode.HTML,
        )
        return

    status = await update.message.reply_text(
        f"📊 {theme.title} 시세 조회 중... ({len(theme.tickers)}개 종목)"
    )

    try:
        rows = await asyncio.to_thread(_fetch_theme, theme)
    except Exception as e:
        logger.exception("Theme fetch failed")
        await status.edit_text(f"❌ 조회 실패: {type(e).__name__}: {e}")
        return

    text = _format_theme(theme, rows)
    await status.edit_text(text, parse_mode=ParseMode.HTML)


def _theme_index() -> str:
    lines = ["<b>🏷 사용 가능한 테마</b>", "<code>/theme &lt;키&gt;</code> 형식으로 조회\n"]
    cur_section = None
    for t in themes.list_themes():
        # break sections with the first emoji symbol — purely cosmetic
        lines.append(f"<code>{t.key:14}</code> {t.title} — {t.desc}")
    return "\n".join(lines)


def _fetch_theme(theme: themes.Theme) -> list[_Row]:
    out: list[_Row] = []
    for symbol_text in theme.tickers:
        ticker = parser.parse(symbol_text)
        if ticker is None:
            out.append(_Row(name=symbol_text, symbol="?", price=None,
                            change_pct=None, currency="?", error="종목 못 찾음"))
            continue
        try:
            q = fetcher.fetch_quote(ticker)
        except Exception as e:
            logger.warning("Theme quote failed for %s: %s", symbol_text, e)
            out.append(_Row(name=ticker.display_name, symbol=ticker.symbol,
                            price=None, change_pct=None, currency="?",
                            error=type(e).__name__))
            continue
        out.append(_Row(
            name=ticker.display_name,
            symbol=ticker.symbol,
            price=q.price,
            change_pct=q.change_pct,
            currency=q.currency,
        ))
    return out


def _format_theme(theme: themes.Theme, rows: list[_Row]) -> str:
    valid = [r for r in rows if r.price is not None and r.change_pct is not None]
    invalid = [r for r in rows if r not in valid]
    valid.sort(key=lambda r: r.change_pct or 0, reverse=True)

    lines = [f"<b>{theme.title}</b>  <i>{theme.desc}</i>\n"]

    body = []
    name_w = max((len(r.name) for r in valid), default=10)
    for r in valid:
        arrow = "📈" if (r.change_pct or 0) >= 0 else "📉"
        price_fmt = fmt_money(r.price, r.currency)
        body.append(
            f"{arrow} {r.name:<{name_w}}  {price_fmt:>12} {r.currency:<3}  {r.change_pct:+6.2f}%"
        )
    if body:
        lines.append("<pre>" + "\n".join(body) + "</pre>")

    if valid:
        avg = sum((r.change_pct or 0) for r in valid) / len(valid)
        winners = sum(1 for r in valid if (r.change_pct or 0) > 0)
        losers = sum(1 for r in valid if (r.change_pct or 0) < 0)
        lines.append(
            f"\n📊 평균 {avg:+.2f}%  |  상승 {winners}  하락 {losers}  보합 {len(valid) - winners - losers}"
        )

    if invalid:
        lines.append("\n⚠️ 시세 조회 실패")
        for r in invalid:
            lines.append(f"• {r.name} ({r.error})")

    return "\n".join(lines)

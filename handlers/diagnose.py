"""/diagnose — Gemini-powered portfolio review.

Pipeline:
  1. Read positions from sheet
  2. Fetch current quotes + fundamentals (sector, beta, marcap)
  3. Compute basic stats (currency exposure, sector concentration)
  4. Hand the structured snapshot to Gemini → narrative diagnosis
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass

from google import genai
from google.genai import types
from telegram import Update
from telegram.ext import ContextTypes

from handlers.portfolio import _cash_currency
from services import fetcher, parser
from services.format import fmt_money
from services.gemini_retry import call_with_fallback
from services.sheets import PortfolioSheet

logger = logging.getLogger(__name__)


@dataclass
class _Holding:
    name: str
    code: str
    market: str          # KRX/US/COIN/CASH
    sector: str | None
    industry: str | None
    quantity: float
    avg_price: float
    current_price: float
    value: float         # in original currency
    currency: str
    pnl: float
    pnl_pct: float
    beta: float | None


SYSTEM_INSTRUCTION = (
    "당신은 한국어 금융 자문 보조 AI입니다. 사용자의 실제 포트폴리오를 진단합니다.\n"
    "엄격한 규칙:\n"
    "1. 입력으로 받은 데이터(보유 종목·수량·평단·수익률·섹터·베타)만 사용. 가격이나 수치를 절대 지어내지 마세요.\n"
    "2. 출력은 다음 5개 섹션:\n"
    "   📊 포트폴리오 요약 — 통화별 비중, 종목 수, 평균 수익률\n"
    "   🏭 섹터/스타일 분포 — 어디에 편중됐는지, 분산 정도\n"
    "   ✅ 강점 — 잘 구성된 부분 (있다면)\n"
    "   ⚠️ 리스크 — 편중·중복·고변동·기타 우려\n"
    "   💡 제안 — 일반적 개선 방향 (구체적인 매수/매도 권유 금지)\n"
    "3. 한국어. 불필요하게 길지 않게. 매 섹션 3~5줄.\n"
    "4. 마지막에: '⚠️ 본 진단은 참고용이며 투자 손실 책임은 본인에게 있습니다.'"
)


async def diagnose_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    if sheet is None:
        await update.message.reply_text(
            "❌ 포트폴리오가 설정되지 않았습니다. (Google Sheets 연동 필요)"
        )
        return

    cfg = context.bot_data["config"]
    status = await update.message.reply_text("🔬 포트폴리오 진단 중... (10~30초)")

    try:
        report = await asyncio.to_thread(_run_diagnose, sheet, cfg)
    except RuntimeError as e:
        await status.edit_text(f"⚠️ {e}")
        return
    except Exception as e:
        logger.exception("Diagnose failed")
        await status.edit_text(f"❌ 진단 실패: {type(e).__name__}: {e}")
        return

    await status.edit_text(report)


# --- Implementation ----------------------------------------------------

def _run_diagnose(sheet: PortfolioSheet, cfg) -> str:
    positions = sheet.read_positions()
    if not positions:
        raise RuntimeError("포트폴리오가 비어있습니다.")

    holdings: list[_Holding] = []
    cash_by_ccy: dict[str, float] = defaultdict(float)

    for p in positions:
        cash_ccy = _cash_currency(p.symbol_text)
        if cash_ccy is not None:
            cash_by_ccy[cash_ccy] += p.quantity
            continue

        ticker = parser.parse(p.symbol_text)
        if ticker is None:
            continue
        try:
            q = fetcher.fetch_quote(ticker)
        except Exception as e:
            logger.warning("Quote failed for %s: %s", p.symbol_text, e)
            continue
        # Fundamentals optional — used for sector/beta only
        try:
            f = fetcher.fetch_fundamentals(ticker)
        except Exception:
            f = None

        value = q.price * p.quantity
        pnl = (q.price - p.avg_price) * p.quantity
        pnl_pct = ((q.price - p.avg_price) / p.avg_price * 100) if p.avg_price else 0
        holdings.append(_Holding(
            name=ticker.display_name,
            code=ticker.symbol,
            market=ticker.market,
            sector=f.sector if f else None,
            industry=f.industry if f else None,
            quantity=p.quantity,
            avg_price=p.avg_price,
            current_price=q.price,
            value=value,
            currency=q.currency,
            pnl=pnl,
            pnl_pct=pnl_pct,
            beta=f.beta if f else None,
        ))

    if not holdings and not cash_by_ccy:
        raise RuntimeError("진단할 보유 종목이 없습니다.")

    snapshot = _build_snapshot_for_ai(holdings, cash_by_ccy)
    return _ai_diagnose(snapshot, cfg)


def _build_snapshot_for_ai(
    holdings: list[_Holding], cash_by_ccy: dict[str, float]
) -> str:
    lines: list[str] = []

    # Currency-level totals (so AI can talk about exposure)
    by_ccy_value: dict[str, float] = defaultdict(float)
    by_ccy_cost: dict[str, float] = defaultdict(float)
    for h in holdings:
        by_ccy_value[h.currency] += h.value
        by_ccy_cost[h.currency] += h.avg_price * h.quantity
    for ccy, amt in cash_by_ccy.items():
        by_ccy_value[ccy] += amt

    lines.append("[포트폴리오 합계 — 통화별]")
    for ccy in sorted(by_ccy_value.keys()):
        cost = by_ccy_cost.get(ccy, 0)
        val = by_ccy_value[ccy]
        cash = cash_by_ccy.get(ccy, 0)
        pnl = val - cost - cash
        pnl_pct = (pnl / cost * 100) if cost else 0
        lines.append(
            f"- {ccy}: 총평가 {fmt_money(val, ccy)} {ccy}, "
            f"종목원금 {fmt_money(cost, ccy)} {ccy}, "
            f"손익 {fmt_money(pnl, ccy, signed=True)} {ccy} ({pnl_pct:+.2f}%), "
            f"예수금 {fmt_money(cash, ccy)} {ccy}"
        )

    # Sector aggregation per currency (helpful for KRX)
    sector_value: dict[str, float] = defaultdict(float)
    for h in holdings:
        key = h.sector or "기타"
        sector_value[key] += h.value
    if sector_value:
        lines.append("\n[섹터별 평가금액 합계]")
        for sect, v in sorted(sector_value.items(), key=lambda kv: -kv[1]):
            lines.append(f"- {sect}: 평가 {v:,.0f}")

    lines.append("\n[보유 종목 상세]")
    for h in holdings:
        sector = h.sector or "?"
        beta_str = f"β={h.beta:.2f}" if h.beta is not None else "β=?"
        lines.append(
            f"- {h.name} ({h.code}, {h.market}, {sector}, {beta_str}): "
            f"{h.quantity:g}주 × {fmt_money(h.current_price, h.currency)} = "
            f"{fmt_money(h.value, h.currency)} {h.currency}, "
            f"손익 {h.pnl_pct:+.2f}%"
        )

    if cash_by_ccy:
        lines.append("\n[예수금]")
        for ccy, amt in cash_by_ccy.items():
            lines.append(f"- {ccy}: {fmt_money(amt, ccy)}")

    return "\n".join(lines)


def _ai_diagnose(snapshot: str, cfg) -> str:
    prompt = (
        "아래 사용자의 실제 포트폴리오 스냅샷을 분석해주세요.\n\n"
        f"{snapshot}\n\n"
        "위 데이터만 사용해 시스템 지시에 따른 5개 섹션 진단을 작성해주세요."
    )
    client = genai.Client(api_key=cfg.gemini_api_key)

    def _call(model_name: str) -> str:
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
            ),
        )
        text = (resp.text or "").strip()
        if not text:
            raise RuntimeError("empty diagnosis")
        return text

    try:
        return call_with_fallback(_call, cfg.gemini_models)
    except Exception as e:
        logger.exception("AI diagnose failed: %s", e)
        return (
            "🔬 AI 진단 호출 실패\n\n현재 모델이 모두 응답하지 못했습니다. "
            "잠시 후 다시 시도해주세요."
        )

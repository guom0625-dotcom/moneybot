"""Gemini-powered narrative analysis.

Key anti-hallucination rules:
  * All numeric facts come from our own data fetcher and are injected verbatim.
  * The model is told to never invent figures, only interpret what's given.
  * News context is gathered via Google Search Grounding so claims have sources.
"""
from __future__ import annotations

import logging

import google.generativeai as genai

from services.analyzer import Indicators
from services.fetcher import Quote
from services.parser import Ticker

logger = logging.getLogger(__name__)

_configured = False


def _configure(api_key: str) -> None:
    global _configured
    if _configured:
        return
    genai.configure(api_key=api_key)
    _configured = True


SYSTEM_INSTRUCTION = (
    "당신은 한국어 금융 분석 보조 AI입니다. 사용자에게 투자 참고자료를 제공합니다.\n"
    "엄격한 규칙:\n"
    "1. 숫자(주가, 지표값, 재무 수치)는 입력으로 받은 데이터만 사용하세요. 절대 추정하거나 지어내지 마세요.\n"
    "2. 뉴스 정보는 Google 검색으로 확인된 내용만 인용하세요.\n"
    "3. 출력은 다음 두 섹션으로 작성하세요:\n"
    "   📰 최근 뉴스 요약 — 검색된 핵심 뉴스 3~5개를 한 줄씩 (날짜와 출처 포함)\n"
    "   🔮 전망 — 기술적 지표 해석 + 뉴스 기반 단기/중기 시각, 리스크 요인\n"
    "4. 마지막 줄에 반드시 다음을 추가하세요: '⚠️ 본 분석은 참고용이며 투자 손실 책임은 본인에게 있습니다.'\n"
    "5. 매수/매도를 단정적으로 권유하지 마세요."
)


def analyze(
    ticker: Ticker,
    quote: Quote,
    ind: Indicators,
    api_key: str,
    model_name: str = "gemini-2.5-flash",
) -> str:
    _configure(api_key)

    facts = _format_facts(ticker, quote, ind)

    prompt = (
        f"{SYSTEM_INSTRUCTION}\n\n"
        f"분석 대상: {ticker.display_name} ({ticker.symbol})\n\n"
        f"[제공된 실제 데이터 — 이 숫자만 사용]\n{facts}\n\n"
        f"위 데이터와 Google 검색으로 찾은 최근 뉴스를 바탕으로 분석을 작성해주세요."
    )

    try:
        model = genai.GenerativeModel(
            model_name,
            tools=[{"google_search": {}}],  # Grounding
        )
        response = model.generate_content(prompt)
        return (response.text or "").strip() or _fallback_message()
    except Exception as e:
        logger.exception("Gemini call failed: %s", e)
        # Retry without search grounding (older models / quota)
        try:
            model = genai.GenerativeModel(model_name)
            response = model.generate_content(prompt)
            return (response.text or "").strip() or _fallback_message()
        except Exception as e2:
            logger.exception("Gemini fallback also failed: %s", e2)
            return _fallback_message()


def _format_facts(ticker: Ticker, q: Quote, ind: Indicators) -> str:
    cur = q.currency
    lines = [
        f"- 현재가: {q.price:,.2f} {cur}",
        f"- 전일대비: {q.change:+,.2f} {cur} ({q.change_pct:+.2f}%)",
        f"- 거래량: {q.volume:,.0f}",
    ]
    if q.high_52w is not None:
        lines.append(f"- 52주 최고: {q.high_52w:,.2f} {cur}")
    if q.low_52w is not None:
        lines.append(f"- 52주 최저: {q.low_52w:,.2f} {cur}")
    if ind.ma5 is not None:
        lines.append(f"- MA5: {ind.ma5:,.2f}")
    if ind.ma20 is not None:
        lines.append(f"- MA20: {ind.ma20:,.2f}")
    if ind.ma60 is not None:
        lines.append(f"- MA60: {ind.ma60:,.2f}")
    if ind.rsi14 is not None:
        lines.append(f"- RSI(14): {ind.rsi14:.1f}")
    if ind.macd is not None and ind.macd_signal is not None:
        lines.append(f"- MACD: {ind.macd:.3f} / Signal: {ind.macd_signal:.3f}")
    if ind.bb_upper is not None and ind.bb_lower is not None:
        lines.append(
            f"- 볼린저: 상단 {ind.bb_upper:,.2f} / 하단 {ind.bb_lower:,.2f}"
        )
    if ind.support is not None and ind.resistance is not None:
        lines.append(
            f"- 60일 지지/저항: {ind.support:,.2f} / {ind.resistance:,.2f}"
        )
    return "\n".join(lines)


def _fallback_message() -> str:
    return (
        "🔮 AI 전망\n"
        "현재 AI 분석을 가져오지 못했습니다. 위 차트와 지표를 참고해주세요.\n"
        "⚠️ 본 분석은 참고용이며 투자 손실 책임은 본인에게 있습니다."
    )

"""Gemini-powered narrative analysis (google-genai SDK).

Anti-hallucination rules:
  * Numeric facts come from our own data fetcher and are injected verbatim.
  * The model is told to never invent figures, only interpret what's given.
  * News context is gathered via Google Search Grounding so claims have sources.
"""
from __future__ import annotations

import logging

from google import genai
from google.genai import types

from services.analyzer import Indicators
from services.fetcher import Quote
from services.format import fmt_money
from services.gemini_retry import call_with_fallback
from services.parser import Ticker

logger = logging.getLogger(__name__)


SYSTEM_INSTRUCTION = (
    "당신은 한국어 금융 분석 보조 AI입니다. 사용자에게 투자 참고자료를 제공합니다.\n"
    "엄격한 규칙:\n"
    "1. 숫자(주가, 지표값, 재무 수치)는 입력으로 받은 데이터만 사용하세요. 절대 추정하거나 지어내지 마세요.\n"
    "2. 뉴스 정보는 Google 검색으로 확인된 내용만 인용하세요. 출처와 날짜를 명시하세요.\n"
    "3. 출력 구조:\n"
    "   📰 최근 뉴스 요약 — 검색된 핵심 뉴스 3~5개 (날짜·출처 포함)\n"
    "   🔮 전망 — 기술적 지표 해석 + 뉴스 기반 시각, 리스크 요인\n"
    "4. 마지막 줄에 반드시: '⚠️ 본 분석은 참고용이며 투자 손실 책임은 본인에게 있습니다.'\n"
    "5. 매수/매도를 단정적으로 권유하지 마세요."
)


def analyze(
    ticker: Ticker,
    quote: Quote,
    ind: Indicators,
    api_key: str,
    models: list[str],
) -> str:
    facts = _format_facts(ticker, quote, ind)
    prompt = (
        f"분석 대상: {ticker.display_name} ({ticker.symbol})\n\n"
        f"[제공된 실제 데이터 — 이 숫자만 사용]\n{facts}\n\n"
        "위 데이터와 Google 검색으로 찾은 최근 뉴스를 바탕으로 분석을 작성해주세요."
    )

    client = genai.Client(api_key=api_key)

    def _call_grounded(model_name: str) -> str:
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=[types.Tool(google_search=types.GoogleSearch())],
            ),
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Empty grounded response")
        return text

    def _call_plain(model_name: str) -> str:
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION),
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Empty plain response")
        return text

    # 1) Try with Google Search grounding (full retry cycle).
    try:
        return call_with_fallback(_call_grounded, models)
    except Exception as e:
        logger.warning("Grounded analysis exhausted retries: %s", e)

    # 2) Fall back to non-grounded (still cycle through models).
    try:
        text = call_with_fallback(_call_plain, models)
        return text + "\n\n(※ 뉴스 검색 미적용)"
    except Exception as e:
        logger.exception("Non-grounded analysis also exhausted retries: %s", e)

    return _fallback_message()


def _format_facts(ticker: Ticker, q: Quote, ind: Indicators) -> str:
    cur = q.currency
    lines = [
        f"- 현재가: {fmt_money(q.price, cur)} {cur}",
        f"- 전일대비: {fmt_money(q.change, cur, signed=True)} {cur} ({q.change_pct:+.2f}%)",
        f"- 거래량: {q.volume:,.0f}",
    ]
    if q.high_52w is not None:
        lines.append(f"- 52주 최고: {fmt_money(q.high_52w, cur)} {cur}")
    if q.low_52w is not None:
        lines.append(f"- 52주 최저: {fmt_money(q.low_52w, cur)} {cur}")
    if ind.ma5 is not None:
        lines.append(f"- MA5: {fmt_money(ind.ma5, cur)}")
    if ind.ma20 is not None:
        lines.append(f"- MA20: {fmt_money(ind.ma20, cur)}")
    if ind.ma60 is not None:
        lines.append(f"- MA60: {fmt_money(ind.ma60, cur)}")
    if ind.rsi14 is not None:
        lines.append(f"- RSI(14): {ind.rsi14:.1f}")
    if ind.macd is not None and ind.macd_signal is not None:
        lines.append(f"- MACD: {ind.macd:.3f} / Signal: {ind.macd_signal:.3f}")
    if ind.bb_upper is not None and ind.bb_lower is not None:
        lines.append(
            f"- 볼린저: 상단 {fmt_money(ind.bb_upper, cur)} / 하단 {fmt_money(ind.bb_lower, cur)}"
        )
    if ind.support is not None and ind.resistance is not None:
        lines.append(
            f"- 60일 지지/저항: {fmt_money(ind.support, cur)} / {fmt_money(ind.resistance, cur)}"
        )
    return "\n".join(lines)


def _fallback_message() -> str:
    return (
        "🔮 AI 전망\n"
        "현재 AI 분석을 가져오지 못했습니다. 위 차트와 지표를 참고해주세요.\n"
        "⚠️ 본 분석은 참고용이며 투자 손실 책임은 본인에게 있습니다."
    )

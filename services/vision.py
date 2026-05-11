"""Extract portfolio positions from a screenshot using Gemini vision."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from google import genai
from google.genai import types

from services.gemini_retry import call_with_fallback

logger = logging.getLogger(__name__)


@dataclass
class ExtractedPosition:
    symbol: str
    quantity: float
    avg_price: float
    currency: str | None = None


SYSTEM = (
    "당신은 한국 사용자의 증권사/거래소 앱 스크린샷에서 보유 종목을 추출하는 도구입니다.\n"
    "다음 항목만 추출하세요:\n"
    "  - symbol: 종목명. 한국어 우선, 없으면 영문 티커.\n"
    "  - quantity: 보유 수량 (숫자, 콤마 제거).\n"
    "  - avg_price: 1주(또는 1코인)당 평균 매수 단가 (숫자, 콤마/원 제거). \n"
    "    * 평가금액·총매수금액·현재가는 절대 사용하지 마세요.\n"
    "  - currency: 'KRW' 또는 'USD' (코인은 KRW로 표시되면 KRW).\n"
    "추출이 모호하거나 단가/수량이 명확하지 않은 종목은 결과에서 제외하세요.\n"
    "추출 결과가 없으면 빈 배열을 반환하세요. JSON만 출력하세요."
)


SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "symbol": {"type": "STRING"},
            "quantity": {"type": "NUMBER"},
            "avg_price": {"type": "NUMBER"},
            "currency": {"type": "STRING", "enum": ["KRW", "USD"]},
        },
        "required": ["symbol", "quantity", "avg_price"],
    },
}


def extract_positions(
    image_bytes: bytes,
    mime_type: str,
    api_key: str,
    models: list[str],
) -> list[ExtractedPosition]:
    client = genai.Client(api_key=api_key)

    def _call(model_name: str) -> str:
        response = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                "위 스크린샷에서 보유 종목 정보를 JSON 배열로 추출하세요.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM,
                response_mime_type="application/json",
                response_schema=SCHEMA,
            ),
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Gemini returned empty response")
        return text

    text = call_with_fallback(_call, models)

    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Vision returned non-JSON: %r", text[:200])
        return []

    out: list[ExtractedPosition] = []
    for item in raw:
        try:
            sym = str(item.get("symbol", "")).strip()
            qty = float(item.get("quantity"))
            avg = float(item.get("avg_price"))
            cur = item.get("currency")
            if not sym or qty <= 0 or avg <= 0:
                continue
            out.append(
                ExtractedPosition(
                    symbol=sym,
                    quantity=qty,
                    avg_price=avg,
                    currency=cur if cur in ("KRW", "USD") else None,
                )
            )
        except (TypeError, ValueError):
            continue
    return out

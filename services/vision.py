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
    current_price: float | None = None   # 현재가 — used for avg_price derivation fallback
    return_pct: float | None = None      # 수익률% — used for avg_price derivation fallback


SYSTEM = (
    "당신은 한국 사용자의 증권사/거래소 앱 스크린샷에서 보유 종목을 추출하는 도구입니다.\n\n"
    "[기본 항목]\n"
    "  - symbol: 종목명. 한국어 우선, 없으면 영문 티커.\n"
    "  - quantity: 보유 수량 (숫자, 콤마 제거).\n"
    "  - avg_price: 1주(또는 1코인)당 평균 매수 단가.\n"
    "    * 다음 라벨 중 하나가 있는 칼럼만 사용: '평단', '평단가', '평균단가', '매입단가', '매수단가', '취득단가'\n"
    "    * 절대 금지 — '현재가', '시가', '종가', '평가금액', '평가단가'를 avg_price로 사용하지 마세요.\n"
    "    * 평단가 칼럼을 화면에서 찾을 수 없으면 avg_price = 0 으로 두세요. (봇이 수익률에서 역산함)\n"
    "  - currency: 'KRW' 또는 'USD' (코인이 KRW로 표시되면 KRW).\n"
    "  - current_price (선택): 1주당 현재가. '현재가/시가/종가' 칼럼.\n"
    "  - return_pct (선택): 수익률(%). '수익률', '평가수익률', '손익률' 칼럼. 음수도 가능.\n"
    "    → current_price와 return_pct 둘 다 있으면 봇이 avg_price = current_price / (1 + return_pct/100) 으로 역산합니다.\n\n"
    "[예수금 / 현금성 자산 — 분류 규칙]\n"
    "(A) 순수 예수금 (현금잔고, 예수금, 원화예수금, 외화예수금):\n"
    "  · symbol = '예수금(KRW)' 또는 '예수금(USD)' 로 통일\n"
    "  · quantity = 표시된 금액 그대로 (KRW/USD)\n"
    "  · avg_price = 1\n"
    "(B) MMF / 머니마켓펀드 / 단기금융펀드 / 종류형MMF / CMA / RP:\n"
    "  · symbol = 화면의 펀드명을 그대로 유지 (예: '삼성신종종류형MMF', '미래에셋RP'). \n"
    "    절대로 '예수금(KRW)'로 단순화하지 말 것 — 이름에 MMF/CMA/RP/펀드 단어가 남아있어야 함.\n"
    "  · quantity = 화면에 보이는 '보유수량' 또는 '평가금액' 숫자를 그대로 (계산 금지).\n"
    "  · avg_price = 화면에 보이는 매수단가 또는 NAV (없으면 1).\n"
    "  · 곱하기·나누기 등 어떤 연산도 절대 하지 마세요. 봇이 후처리합니다.\n\n"
    "[중복 종목 처리]\n"
    "  · 같은 종목이 여러 계좌에 걸쳐 있으면 하나의 행으로 합산하세요.\n"
    "    · quantity = 합계, avg_price = 가중평균.\n"
    "  · MMF/예수금도 통화별로 한 행으로 합산.\n\n"
    "[기타]\n"
    "  · quantity가 0이거나 평가금액이 0인 항목은 결과에서 제외하세요.\n"
    "  · 추출이 모호한 항목은 제외하세요.\n"
    "  · 결과가 없으면 빈 배열을 반환하세요. JSON만 출력하세요."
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
            "current_price": {"type": "NUMBER"},
            "return_pct": {"type": "NUMBER"},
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
            avg = float(item.get("avg_price") or 0)  # 0 = "couldn't read"; bot will derive
            cur = item.get("currency")
            if not sym or qty <= 0:
                continue

            def _opt_float(key: str) -> float | None:
                v = item.get(key)
                if v is None or v == "":
                    return None
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return None

            out.append(
                ExtractedPosition(
                    symbol=sym,
                    quantity=qty,
                    avg_price=avg,
                    currency=cur if cur in ("KRW", "USD") else None,
                    current_price=_opt_float("current_price"),
                    return_pct=_opt_float("return_pct"),
                )
            )
        except (TypeError, ValueError):
            continue
    return out

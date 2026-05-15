"""DART (전자공시시스템) OpenAPI client.

Strategy: fetch a day's full filing list (paginated), filter client-side by
the user's tracked corp_codes. This uses ~5 API calls per day regardless of
how many tickers are watched, vs N calls if we queried per-corp_code.

corp_code (DART's 8-digit ID) ≠ stock_code (KRX 6-digit). DART provides a
master mapping via /api/corpCode.xml — a ZIP we download once and cache.
"""
from __future__ import annotations

import io
import logging
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

BASE = "https://opendart.fss.or.kr/api"
_TIMEOUT = 15

# DART 공시 유형 코드
PBLNTF_TYPES = {
    "A": "정기공시",
    "B": "주요사항보고",
    "C": "발행공시",
    "D": "지분공시",
    "E": "기타공시",
    "F": "외부감사관련",
    "G": "펀드공시",
    "H": "자산유동화",
    "I": "거래소공시",
    "J": "공정위공시",
}

# Filings most relevant to retail price-watchers — used to flag in summary.
HIGH_IMPACT_TYPES = {"B", "C", "D"}


@dataclass(frozen=True)
class Filing:
    rcept_no: str        # 공시 고유번호 → URL 만들 때 사용
    corp_name: str
    corp_code: str
    stock_code: str | None
    report_nm: str       # 공시 제목 (예: "주요사항보고서(자기주식취득결정)")
    rcept_dt: str        # YYYYMMDD
    flr_nm: str          # 제출인
    rm: str | None       # 비고

    @property
    def url(self) -> str:
        return f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={self.rcept_no}"

    @property
    def pblntf_type_code(self) -> str:
        # 공시유형 → 첫 글자만 보면 됨 (보고서명에 'B'/'C' 표기되진 않음)
        # 보고서명 패턴으로 분류
        nm = self.report_nm
        if "주요사항보고" in nm or "공정공시" in nm:
            return "B"
        if "증권신고" in nm or "투자설명서" in nm:
            return "C"
        if "주식등의대량보유" in nm or "임원·주요주주" in nm:
            return "D"
        if "사업보고서" in nm or "분기보고서" in nm or "반기보고서" in nm:
            return "A"
        return "E"

    @property
    def is_high_impact(self) -> bool:
        return self.pblntf_type_code in HIGH_IMPACT_TYPES


# --- corp_code mapping ------------------------------------------------

def fetch_corp_code_map(api_key: str, cache_path: Path) -> dict[str, str]:
    """Returns {stock_code: corp_code} for all listed companies.
    Cached to disk; refresh by deleting the cache file."""
    if cache_path.exists():
        try:
            return _parse_cached_map(cache_path)
        except Exception as e:
            logger.warning("Corp-code cache unreadable, refetching: %s", e)

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"{BASE}/corpCode.xml"
    resp = requests.get(url, params={"crtfc_key": api_key}, timeout=30)
    resp.raise_for_status()
    # DART returns the ZIP as binary even when content-type is XML on errors
    if not resp.content[:2] == b"PK":
        # likely an XML error response
        raise RuntimeError(
            f"DART corpCode returned non-ZIP (size={len(resp.content)}): "
            f"{resp.text[:200]}"
        )
    with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
        with z.open("CORPCODE.xml") as f:
            xml_bytes = f.read()
    cache_path.write_bytes(xml_bytes)
    return _parse_corp_xml(xml_bytes)


def _parse_cached_map(cache_path: Path) -> dict[str, str]:
    return _parse_corp_xml(cache_path.read_bytes())


def _parse_corp_xml(xml_bytes: bytes) -> dict[str, str]:
    """CORPCODE.xml schema:
    <result>
      <list>
        <corp_code>00126380</corp_code>
        <corp_name>삼성전자</corp_name>
        <stock_code>005930</stock_code>   <!-- 상장사만 채워짐, 비상장은 공백 -->
        <modify_date>20240101</modify_date>
      </list>
      ...
    </result>
    """
    root = ET.fromstring(xml_bytes)
    out: dict[str, str] = {}
    for item in root.findall("list"):
        stock = (item.findtext("stock_code") or "").strip()
        if not stock or stock == " ":
            continue
        corp = (item.findtext("corp_code") or "").strip()
        if not corp:
            continue
        out[stock] = corp
    return out


# --- filing list ------------------------------------------------------

def list_filings_for_date(
    api_key: str,
    date: str,
    page_count: int = 100,
) -> list[Filing]:
    """Fetch all filings for a single date (YYYYMMDD). Returns empty list
    on transient errors (network, rate limit) — caller decides what to do.
    """
    out: list[Filing] = []
    page_no = 1
    while True:
        try:
            resp = requests.get(
                f"{BASE}/list.json",
                params={
                    "crtfc_key": api_key,
                    "bgn_de": date,
                    "end_de": date,
                    "page_no": page_no,
                    "page_count": page_count,
                },
                timeout=_TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            logger.warning("DART list fetch failed (date=%s page=%d): %s",
                          date, page_no, e)
            break

        status = data.get("status")
        if status == "013":  # no data
            break
        if status != "000":
            logger.warning("DART list status=%s msg=%s",
                          status, data.get("message"))
            break

        for item in data.get("list", []):
            out.append(Filing(
                rcept_no=str(item.get("rcept_no", "")),
                corp_name=str(item.get("corp_name", "")),
                corp_code=str(item.get("corp_code", "")),
                stock_code=(item.get("stock_code") or "").strip() or None,
                report_nm=str(item.get("report_nm", "")),
                rcept_dt=str(item.get("rcept_dt", "")),
                flr_nm=str(item.get("flr_nm", "")),
                rm=item.get("rm") or None,
            ))

        total_page = int(data.get("total_page", 1))
        if page_no >= total_page:
            break
        page_no += 1

    return out


def filter_filings_by_codes(
    filings: list[Filing], stock_codes: set[str]
) -> list[Filing]:
    """Keep only filings whose stock_code is in the given set."""
    return [f for f in filings if f.stock_code in stock_codes]


def kst_today_str() -> str:
    """Today's date in KST as YYYYMMDD."""
    from datetime import timedelta, timezone
    kst = timezone(timedelta(hours=9))
    return datetime.now(kst).strftime("%Y%m%d")

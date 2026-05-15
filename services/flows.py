"""Foreign / institutional net trading flows.

Data source: Naver Finance per-stock '외국인/기관 매매' page
(/item/frgn.naver?code=...).

Why Naver and not pykrx: pykrx's investor endpoints require KRX login
credentials (KRX_ID/KRX_PW env vars). Naver's per-stock page is publicly
scrape-able and stable. The trade-off is no market-wide ranking — flows
are fetched per ticker, so we focus on the user's portfolio + watch list.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_UA = "Mozilla/5.0 (compatible; moneybot/1.0)"
_TIMEOUT = 8


@dataclass
class FlowDay:
    date: str          # "2026.05.11"
    close: int         # 종가
    inst_net_vol: int  # 기관 순매매량 (주식 수)
    foreign_net_vol: int  # 외국인 순매매량 (주식 수)

    @property
    def inst_net_value(self) -> int:
        """approx KRW value = volume × close"""
        return self.inst_net_vol * self.close

    @property
    def foreign_net_value(self) -> int:
        return self.foreign_net_vol * self.close


def fetch_flows(code: str, days: int = 5) -> list[FlowDay]:
    """Fetch recent daily flows for a KRX 6-digit code.

    Returns most-recent first. Empty list if the page can't be parsed.
    """
    if not re.fullmatch(r"\d{6}", code):
        return []

    url = f"https://finance.naver.com/item/frgn.naver?code={code}"
    try:
        resp = requests.get(url, headers={"User-Agent": _UA}, timeout=_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        logger.warning("Naver flows fetch failed for %s: %s", code, e)
        return []

    soup = BeautifulSoup(resp.text, "lxml")
    target = None
    for table in soup.find_all("table"):
        headers = [th.get_text(strip=True) for th in table.find_all("th")]
        if "날짜" in headers and "기관" in "".join(headers):
            target = table
            break
    if target is None:
        return []

    out: list[FlowDay] = []
    for tr in target.find_all("tr"):
        cells = [td.get_text(strip=True) for td in tr.find_all("td")]
        # Expected: 날짜, 종가, 전일비, 등락률, 거래량, 기관순매매, 외국인순매매, 보유주수, 보유율
        if len(cells) < 7:
            continue
        date = cells[0]
        if not re.match(r"\d{4}\.\d{2}\.\d{2}", date):
            continue
        try:
            close = _to_int(cells[1])
            inst = _to_int(cells[5])
            foreign = _to_int(cells[6])
        except ValueError:
            continue
        out.append(FlowDay(
            date=date,
            close=close,
            inst_net_vol=inst,
            foreign_net_vol=foreign,
        ))
        if len(out) >= days:
            break

    return out


def _to_int(s: str) -> int:
    """Parse Naver numeric strings: '1,599,184', '+1,599,184', '-9,595,937'."""
    s = s.replace(",", "").strip()
    if not s or s == "-":
        return 0
    return int(s)

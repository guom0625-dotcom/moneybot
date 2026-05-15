"""KIS (Korea Investment Securities) OpenAPI client.

READ-ONLY by policy: only quote/inquiry endpoints. Order execution endpoints
(매수/매도 주문) are intentionally NOT implemented — see memory note
'No automated trading'.

OAuth tokens are cached on disk and reused for ~24h to avoid hitting KIS's
'1 token issued per minute' rate limit on restart.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

import requests

logger = logging.getLogger(__name__)

REAL_BASE = "https://openapi.koreainvestment.com:9443"
MOCK_BASE = "https://openapivts.koreainvestment.com:29443"

TR_INQUIRE_PRICE = "FHKST01010100"  # 주식 현재가 시세 (실전·모의 동일)


@dataclass
class KisQuote:
    code: str
    price: float
    change_value: float    # 전일대비
    change_pct: float      # 등락률 %
    open: float
    high: float
    low: float
    volume: int
    market: str            # KOSPI / KOSDAQ / ETF (best-effort)
    raw: dict = field(repr=False, default_factory=dict)


class KisClient:
    def __init__(
        self,
        app_key: str,
        app_secret: str,
        env: str = "real",                # "real" | "mock"
        token_cache_path: Path | None = None,
    ):
        self.app_key = app_key
        self.app_secret = app_secret
        self.env = env
        self.base = REAL_BASE if env == "real" else MOCK_BASE
        self.token_cache_path = token_cache_path
        self._token: str | None = None
        self._token_expires_at: float = 0.0
        self._lock = Lock()
        self._load_cached_token()

    # --- token plumbing ----------------------------------------------

    def _load_cached_token(self) -> None:
        if not self.token_cache_path or not self.token_cache_path.exists():
            return
        try:
            data = json.loads(self.token_cache_path.read_text())
        except Exception:
            return
        # Reuse only if env+key match and there's at least 5 min remaining.
        if (
            data.get("env") == self.env
            and data.get("app_key") == self.app_key
            and float(data.get("expires_at", 0)) > time.time() + 300
        ):
            self._token = data["access_token"]
            self._token_expires_at = float(data["expires_at"])
            remaining = int(self._token_expires_at - time.time())
            logger.info("KIS token loaded from cache (%ds left)", remaining)

    def _save_cached_token(self) -> None:
        if not self.token_cache_path:
            return
        self.token_cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_cache_path.write_text(json.dumps({
            "env": self.env,
            "app_key": self.app_key,
            "access_token": self._token,
            "expires_at": self._token_expires_at,
        }))

    def _ensure_token(self) -> str:
        with self._lock:
            if self._token and self._token_expires_at > time.time() + 300:
                return self._token
            url = f"{self.base}/oauth2/tokenP"
            resp = requests.post(
                url,
                json={
                    "grant_type": "client_credentials",
                    "appkey": self.app_key,
                    "appsecret": self.app_secret,
                },
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            self._token = data["access_token"]
            self._token_expires_at = time.time() + int(data.get("expires_in", 86400))
            self._save_cached_token()
            logger.info(
                "KIS token issued (expires in %ds)", int(data.get("expires_in", 0))
            )
            return self._token

    # --- quote -------------------------------------------------------

    def get_quote(self, code: str) -> KisQuote:
        """Fetch current quote for a KRX 6-digit code.

        FID_COND_MRKT_DIV_CODE='J' covers KOSPI + KOSDAQ + ETF stocks.
        """
        token = self._ensure_token()
        url = f"{self.base}/uapi/domestic-stock/v1/quotations/inquire-price"
        headers = {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {token}",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "tr_id": TR_INQUIRE_PRICE,
            "custtype": "P",
        }
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": code,
        }
        resp = requests.get(url, headers=headers, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("rt_cd") != "0":
            raise RuntimeError(
                f"KIS API error rt_cd={data.get('rt_cd')} msg={data.get('msg1')}"
            )
        out = data.get("output", {})
        return KisQuote(
            code=code,
            price=_safe_float(out.get("stck_prpr")),
            change_value=_safe_float(out.get("prdy_vrss")),
            change_pct=_safe_float(out.get("prdy_ctrt")),
            open=_safe_float(out.get("stck_oprc")),
            high=_safe_float(out.get("stck_hgpr")),
            low=_safe_float(out.get("stck_lwpr")),
            volume=int(_safe_float(out.get("acml_vol"))),
            market=str(out.get("rprs_mrkt_kor_name", "")),
            raw=out,
        )


def _safe_float(v) -> float:
    try:
        return float(v) if v is not None and v != "" else 0.0
    except (TypeError, ValueError):
        return 0.0

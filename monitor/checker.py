"""Evaluate price/change watches against fresh quotes.

Returns a list of (watch, alert_text). Caller is responsible for sending
the message and persisting state changes (last_alerted_*).
"""
from __future__ import annotations

import logging
from datetime import datetime
from dataclasses import dataclass

from monitor.store import Watch
from services import fetcher, parser

logger = logging.getLogger(__name__)


@dataclass
class Alert:
    watch: Watch
    text: str
    one_shot: bool   # if True, caller should remove the watch after sending


def evaluate_all(watches: list[Watch]) -> list[Alert]:
    alerts: list[Alert] = []
    today = datetime.now().strftime("%Y-%m-%d")

    # Group by ticker_text so we fetch each quote at most once.
    by_ticker: dict[str, list[Watch]] = {}
    for w in watches:
        if w.type in ("price", "change"):
            by_ticker.setdefault(w.ticker_text, []).append(w)

    for ticker_text, group in by_ticker.items():
        ticker = parser.parse(ticker_text)
        if ticker is None:
            logger.warning("Watch ticker no longer resolvable: %s", ticker_text)
            continue
        try:
            quote = fetcher.fetch_quote(ticker)
        except Exception as e:
            logger.warning("Quote fetch failed for %s: %s", ticker_text, e)
            continue

        for w in group:
            alert = _eval_one(w, ticker, quote, today)
            if alert is not None:
                alerts.append(alert)

    return alerts


def _eval_one(w: Watch, ticker, quote, today: str) -> Alert | None:
    cur = quote.currency
    fmt = (lambda v: f"{v:,.0f}") if cur == "KRW" else (lambda v: f"{v:,.2f}")

    if w.type == "price":
        if w.target is None or w.direction is None:
            return None
        crossed = (
            (w.direction == "above" and quote.price >= w.target)
            or (w.direction == "below" and quote.price <= w.target)
        )
        if not crossed:
            return None
        arrow = "🔔📈" if w.direction == "above" else "🔔📉"
        text = (
            f"{arrow} 목표가 도달!\n\n"
            f"<b>{ticker.display_name} ({ticker.symbol})</b>\n"
            f"현재가: {fmt(quote.price)} {cur}\n"
            f"목표가: {fmt(w.target)} {cur} ({'이상' if w.direction == 'above' else '이하'})\n"
            f"변동률: {quote.change_pct:+.2f}%"
        )
        return Alert(watch=w, text=text, one_shot=True)

    if w.type == "change":
        if w.threshold_pct is None:
            return None
        pct = quote.change_pct
        direction = "up" if pct >= 0 else "down"
        if abs(pct) < w.threshold_pct:
            return None
        # Don't repeat same direction on same day
        if w.last_alerted_date == today and w.last_alerted_dir == direction:
            return None

        arrow = "🚀" if direction == "up" else "⚠️"
        text = (
            f"{arrow} 급{'등' if direction == 'up' else '락'} 알림!\n\n"
            f"<b>{ticker.display_name} ({ticker.symbol})</b>\n"
            f"현재가: {fmt(quote.price)} {cur}\n"
            f"전일대비: {fmt(abs(quote.change))} ({pct:+.2f}%)\n"
            f"임계치: ±{w.threshold_pct:.1f}%"
        )
        # Mutate watch so caller can persist it
        w.last_alerted_date = today
        w.last_alerted_dir = direction
        return Alert(watch=w, text=text, one_shot=False)

    return None

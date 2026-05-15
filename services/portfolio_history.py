"""Daily portfolio value snapshots — JSON-backed.

Schema (data/portfolio_history.json):
{
  "snapshots": [
    {
      "date": "YYYY-MM-DD",
      "by_currency": {
        "KRW": {"stock_value": 12345, "cash": 678, "total": 13023},
        "USD": {"stock_value": 100, "cash": 50, "total": 150}
      }
    },
    ...
  ]
}

One snapshot per (date, currency). Re-running on the same day overwrites.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Lock

logger = logging.getLogger(__name__)


@dataclass
class CurrencyTotal:
    stock_value: float
    cash: float

    @property
    def total(self) -> float:
        return self.stock_value + self.cash


@dataclass
class Snapshot:
    date: str  # YYYY-MM-DD
    by_currency: dict[str, CurrencyTotal]


class HistoryStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = Lock()

    def load(self) -> list[Snapshot]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text())
        except Exception as e:
            logger.warning("Portfolio history corrupt, starting fresh: %s", e)
            return []
        out: list[Snapshot] = []
        for item in data.get("snapshots", []):
            try:
                by_ccy = {
                    ccy: CurrencyTotal(
                        stock_value=float(d.get("stock_value", 0)),
                        cash=float(d.get("cash", 0)),
                    )
                    for ccy, d in item["by_currency"].items()
                }
                out.append(Snapshot(date=item["date"], by_currency=by_ccy))
            except (KeyError, TypeError, ValueError) as e:
                logger.warning("Skipping malformed snapshot: %s", e)
        out.sort(key=lambda s: s.date)
        return out

    def upsert(self, snapshot: Snapshot) -> None:
        with self._lock:
            snapshots = self.load()
            snapshots = [s for s in snapshots if s.date != snapshot.date]
            snapshots.append(snapshot)
            snapshots.sort(key=lambda s: s.date)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({
                "snapshots": [
                    {
                        "date": s.date,
                        "by_currency": {
                            ccy: {"stock_value": ct.stock_value, "cash": ct.cash}
                            for ccy, ct in s.by_currency.items()
                        },
                    }
                    for s in snapshots
                ]
            }, ensure_ascii=False, indent=2))


def compute_snapshot(sheet, today: str | None = None) -> Snapshot:
    """Read positions from sheet, refresh quotes, build today's snapshot."""
    from handlers.portfolio import _cash_currency
    from services import fetcher, parser

    if today is None:
        today = datetime.now().strftime("%Y-%m-%d")

    positions = sheet.read_positions()
    by_ccy: dict[str, CurrencyTotal] = defaultdict(lambda: CurrencyTotal(0.0, 0.0))

    for p in positions:
        cash_ccy = _cash_currency(p.symbol_text)
        if cash_ccy is not None:
            by_ccy[cash_ccy].cash += p.quantity
            continue

        ticker = parser.parse(p.symbol_text)
        if ticker is None:
            logger.warning("Snapshot: unresolved symbol %s", p.symbol_text)
            continue
        try:
            q = fetcher.fetch_quote(ticker)
        except Exception as e:
            logger.warning("Snapshot: quote failed for %s: %s", p.symbol_text, e)
            continue
        by_ccy[q.currency].stock_value += q.price * p.quantity

    return Snapshot(date=today, by_currency=dict(by_ccy))

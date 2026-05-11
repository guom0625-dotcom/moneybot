"""JSON-backed persistent storage for watches.

Schema (data/watches.json):
{
  "next_id": 4,
  "watches": [
    {
      "id": 1,
      "type": "price",
      "ticker_text": "삼성전자",
      "target": 75000.0,
      "direction": "above",        // crossing direction to alert on
      "created_at": "2026-05-11T10:00:00"
    },
    {
      "id": 2,
      "type": "change",
      "ticker_text": "BTC",
      "threshold_pct": 3.0,         // alert if abs(daily change) >= this
      "last_alerted_date": null,    // YYYY-MM-DD; reset daily
      "last_alerted_dir": null,     // "up" / "down"
      "created_at": "..."
    },
    {
      "id": 3,
      "type": "daily",
      "ticker_text": "AAPL",
      "time": "09:00",              // HH:MM, local time
      "created_at": "..."
    }
  ]
}
"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

WatchType = Literal["price", "change", "daily"]


@dataclass
class Watch:
    id: int
    type: WatchType
    ticker_text: str
    created_at: str
    # price-only
    target: float | None = None
    direction: Literal["above", "below"] | None = None
    # change-only
    threshold_pct: float | None = None
    last_alerted_date: str | None = None
    last_alerted_dir: Literal["up", "down"] | None = None
    # daily-only
    time: str | None = None  # "HH:MM"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Watch":
        return cls(**{k: d.get(k) for k in cls.__dataclass_fields__})


@dataclass
class _State:
    next_id: int = 1
    watches: list[Watch] = field(default_factory=list)


class WatchStore:
    """Thread-safe JSON-backed store. All ops sync — fine for our load."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._state = self._load()

    def _load(self) -> _State:
        if not self.path.exists():
            return _State()
        try:
            raw = json.loads(self.path.read_text())
            return _State(
                next_id=int(raw.get("next_id", 1)),
                watches=[Watch.from_dict(w) for w in raw.get("watches", [])],
            )
        except Exception:
            return _State()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "next_id": self._state.next_id,
                    "watches": [w.to_dict() for w in self._state.watches],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        tmp.replace(self.path)

    def list_all(self) -> list[Watch]:
        with self._lock:
            return list(self._state.watches)

    def add(self, watch_kwargs: dict[str, Any]) -> Watch:
        with self._lock:
            wid = self._state.next_id
            self._state.next_id += 1
            w = Watch(id=wid, **watch_kwargs)
            self._state.watches.append(w)
            self._save()
            return w

    def remove(self, watch_id: int) -> Watch | None:
        with self._lock:
            for i, w in enumerate(self._state.watches):
                if w.id == watch_id:
                    self._state.watches.pop(i)
                    self._save()
                    return w
            return None

    def remove_by_ticker(self, ticker_text: str) -> list[Watch]:
        removed: list[Watch] = []
        with self._lock:
            keep = []
            for w in self._state.watches:
                if w.ticker_text == ticker_text:
                    removed.append(w)
                else:
                    keep.append(w)
            self._state.watches = keep
            if removed:
                self._save()
        return removed

    def update(self, watch: Watch) -> None:
        with self._lock:
            for i, w in enumerate(self._state.watches):
                if w.id == watch.id:
                    self._state.watches[i] = watch
                    self._save()
                    return

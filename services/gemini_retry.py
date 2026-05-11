"""Cycle through fallback Gemini models with retry on transient errors.

Strategy:
  Try models[0] → models[1] → ... → models[-1]
  If all fail, sleep (exponential backoff), then start over.
  Repeat up to `max_cycles` total cycles.

Use for any Gemini call that can hit 503/overloaded/quota errors.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


def call_with_fallback(
    call: Callable[[str], T],
    models: list[str],
    max_cycles: int = 3,
    intra_cycle_delay: float = 1.0,
    base_inter_cycle_delay: float = 3.0,
) -> T:
    """Run `call(model)` cycling through `models`, retrying on failure.

    Raises the last exception if every attempt fails.
    """
    if not models:
        raise ValueError("models list is empty")

    last_exc: Exception | None = None
    attempt = 0
    for cycle in range(max_cycles):
        for model in models:
            attempt += 1
            try:
                logger.info(
                    "Gemini call attempt %d (cycle %d/%d, model=%s)",
                    attempt, cycle + 1, max_cycles, model,
                )
                return call(model)
            except Exception as e:
                last_exc = e
                logger.warning(
                    "Gemini attempt %d failed (model=%s): %s",
                    attempt, model, _short(e),
                )
                if intra_cycle_delay > 0:
                    time.sleep(intra_cycle_delay)
        if cycle < max_cycles - 1:
            sleep_for = base_inter_cycle_delay * (2 ** cycle)
            logger.info(
                "Cycle %d exhausted, waiting %.1fs before next cycle",
                cycle + 1, sleep_for,
            )
            time.sleep(sleep_for)

    assert last_exc is not None
    raise last_exc


def _short(e: Exception) -> str:
    msg = str(e)
    return msg if len(msg) <= 200 else msg[:200] + "..."

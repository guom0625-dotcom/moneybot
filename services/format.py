"""Shared number-formatting helpers.

Convention: KRW values never show decimals; other currencies show 2.
"""
from __future__ import annotations


def fmt_money(value: float | None, currency: str | None = None, signed: bool = False) -> str:
    if value is None:
        return "-"
    fmt_spec = ",.0f" if currency == "KRW" else ",.2f"
    if signed:
        fmt_spec = "+" + fmt_spec
    return format(value, fmt_spec)


def fmt_money_with_unit(value: float | None, currency: str) -> str:
    return f"{fmt_money(value, currency)} {currency}"

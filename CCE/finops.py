"""Shared units for the local FinOps report format.

로컬 FinOps 보고서의 공통 단위."""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

DAY = timedelta(days=1)


def require(condition):
    if not condition:
        raise ValueError("invalid metric response")


def scaled(value, multiplier):
    number = Decimal(str(value))
    require(number.is_finite() and 0 <= number <= 10**9)
    return int((number * multiplier).to_integral_value(rounding=ROUND_HALF_UP))


def summarize(hours):
    if not hours:
        return None
    averages, peaks = zip(*sorted(hours.values()), strict=True)
    return {
        "hours": len(hours),
        "p95_bp": averages[(95 * len(hours) - 1) // 100],
        "peak_bp": max(peaks),
    }

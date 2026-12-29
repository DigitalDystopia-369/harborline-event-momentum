"""Risk controls for the Harborline Event Momentum desk.

All functions are pure and unit-tested offline.
"""

from __future__ import annotations

MAX_GROSS_EXPOSURE = 0.60     # never more than 60% of equity at risk
MAX_SINGLE_WEIGHT = 0.10      # at most 10% of equity notional in one contract
MAX_NAMES = 8                 # at most eight contracts at once
MIN_ORDER_NOTIONAL = 200.0    # skip dust orders (they only add fee noise)
STOP_LOSS_PCT = 0.20          # exit after a 20% adverse move from entry
TAKE_PROFIT_PCT = 0.50        # take profit after a 50% favourable move
TREND_THRESHOLD = 0.015       # minimum risk-adjusted momentum for a position
TRANCHE_INTERVAL_SEC = 1800   # 30 minutes between the two entry tranches


def allowed_notional(equity: float, current_gross: float, price: float,
                       max_weight: float = MAX_SINGLE_WEIGHT) -> float:
    """How much new notional may be opened right now (>= 0)."""
    if equity <= 0.0 or price <= 0.0:
        return 0.0
    headroom = equity * MAX_GROSS_EXPOSURE - current_gross
    per_name = equity * max_weight
    return max(0.0, min(headroom, per_name))


def should_exit(entry_price: float, last_price: float) -> str | None:
    """Return a reason string when an open long YES position should be closed."""
    if entry_price <= 0.0 or last_price <= 0.0:
        return None
    gain = last_price / entry_price - 1.0
    if gain <= -STOP_LOSS_PCT:
        return "stop_loss"
    if gain >= TAKE_PROFIT_PCT:
        return "take_profit"
    return None


def clamp_weight(weight: float) -> float:
    return max(0.0, min(MAX_SINGLE_WEIGHT, weight))

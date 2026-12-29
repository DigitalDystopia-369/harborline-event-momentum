"""Signal library for the Harborline Event Momentum desk (predicted-predictions-week-01).

Pure functions only: plain numbers and lists in, plain numbers out, so the
whole module is unit-tested offline without network access.

Design
------
The venue scores annualised MPPM(gamma = 10) over UTC calendar-day splits
(365 days a year) on binary prediction contracts priced between 0 and 1.
The gamma=10 penalty is steep on daily volatility, and a contract can lose
100% of its value, so the desk:

* trades YES contracts only, and only while their price is in the middle of
  the probability range (a contract near 0 or 1 has tiny upside and a huge
  relative downside);
* ranks them by risk-adjusted momentum (log return over a lookback window
  divided by realised volatility of the contract's own price history);
* sizes each position inversely to volatility, caps each name and the total
  gross exposure, and stops out on a drawdown from entry so one wrong
  outcome cannot dominate the daily variance term.
"""

from __future__ import annotations

import math

HOURS_PER_YEAR = 24 * 365
MIN_PRICE = 0.10
MAX_PRICE = 0.90


def log_returns(closes: list[float]) -> list[float]:
    """Consecutive log returns; empty when fewer than two closes are given."""
    out: list[float] = []
    for i in range(1, len(closes)):
        if closes[i - 1] > 0.0 and closes[i] > 0.0:
            out.append(math.log(closes[i] / closes[i - 1]))
    return out


def volatility(closes: list[float], window: int = 24) -> float | None:
    """Annualised volatility of the last ``window`` hourly log returns.

    A constant-price series returns 0.0 (not None) once enough history exists,
    so a quiet contract is still tradable but gets a small score."""
    rets = log_returns(closes[-(window + 1):])
    if len(rets) < 3:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(HOURS_PER_YEAR)


def momentum_score(closes: list[float], lookback: int = 24, vol_window: int = 24) -> float:
    """Risk-adjusted momentum over ``lookback`` hourly closes: total log
    return divided by volatility (floored at 0.05).  Returns 0.0 when there
    is not enough history or prices are invalid."""
    if len(closes) < lookback + 1:
        return 0.0
    start = closes[-(lookback + 1)]
    end = closes[-1]
    if start <= 0.0 or end <= 0.0:
        return 0.0
    total = math.log(end / start)
    vol = volatility(closes, vol_window)
    if vol is None:
        return 0.0
    return total / max(vol, 0.05)


def trend_direction(score: float, threshold: float = 0.015) -> int:
    """+1 for a long signal, -1 for a short signal, 0 for no signal."""
    if score >= threshold:
        return 1
    if score <= -threshold:
        return -1
    return 0


def price_in_band(price: float, lo: float = MIN_PRICE, hi: float = MAX_PRICE) -> bool:
    """True when a contract's price is in the middle probability range."""
    return lo <= price <= hi


def max_drawdown(closes: list[float]) -> float:
    """Maximum peak-to-trough decline as a positive fraction (0.05 = 5%)."""
    peak = 0.0
    worst = 0.0
    for p in closes:
        if p > peak:
            peak = p
        if peak > 0.0:
            worst = max(worst, (peak - p) / peak)
    return worst


def drawdown_guard(closes: list[float], soft: float = 0.10, hard: float = 0.35) -> float:
    """Multiplier in [0, 1] that fades exposure as drawdown deepens."""
    dd = max_drawdown(closes)
    if dd <= soft:
        return 1.0
    if dd >= hard:
        return 0.0
    return (hard - dd) / (hard - soft)


def position_target(score: float, vol: float | None, equity: float, price: float,
                      max_weight: float = 0.10, target_vol: float = 0.50,
                      min_score: float = 0.015) -> float:
    """Notional target (USD) for one YES contract.

    * 0 when the score is below ``min_score``, the price is outside the
      probability band, or the inputs are invalid.
    * Inverse-volatility weight ``target_vol / vol`` capped at ``max_weight``.
    * Confidence scaling in [0.5, 1.0] from the score strength.
    """
    if price <= 0.0 or equity <= 0.0 or vol is None or vol <= 0.0:
        return 0.0
    if abs(score) < min_score or not price_in_band(price):
        return 0.0
    raw_weight = min(max_weight, target_vol / max(vol, 1e-6))
    confidence = min(1.0, 0.5 + 0.5 * min(1.0, (abs(score) - min_score) / 1.0))
    return equity * raw_weight * confidence


def tranche_notional(target: float, placed: int, first_share: float = 0.5) -> float:
    """Notional of the next entry tranche: first_share at entry, the rest later."""
    if placed <= 0:
        return target * first_share
    if placed == 1:
        return target * (1.0 - first_share)
    return 0.0

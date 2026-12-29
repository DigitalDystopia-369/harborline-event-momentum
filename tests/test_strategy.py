"""Offline unit tests for the Harborline Event Momentum signal library.

Run: python -m unittest discover -s tests -v   (from the repository root)
"""

from __future__ import annotations

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategy import polymarket, risk, signals

UP = [0.30 * (1.002 ** i) for i in range(80)]
DOWN = [0.60 * (0.998 ** i) for i in range(80)]
FLAT = [0.50] * 80


class TestSignals(unittest.TestCase):
    def test_log_returns(self):
        r = signals.log_returns([1.0, 1.1, 1.21])
        self.assertEqual(len(r), 2)
        self.assertAlmostEqual(r[0], math.log(1.1), places=9)

    def test_volatility_zero_on_flat(self):
        self.assertAlmostEqual(signals.volatility([0.5] * 50, 24), 0.0, places=12)

    def test_volatility_none_when_short(self):
        self.assertIsNone(signals.volatility([0.5, 0.51], 24))

    def test_momentum_sign(self):
        self.assertGreater(signals.momentum_score(UP, 24, 24), 0.0)
        self.assertLess(signals.momentum_score(DOWN, 24, 24), 0.0)
        self.assertEqual(signals.momentum_score(FLAT, 24, 24), 0.0)
        self.assertEqual(signals.momentum_score([0.5, 0.6], 24, 24), 0.0)

    def test_trend_direction(self):
        self.assertEqual(signals.trend_direction(0.5), 1)
        self.assertEqual(signals.trend_direction(-0.5), -1)
        self.assertEqual(signals.trend_direction(0.01), 0)

    def test_price_in_band(self):
        self.assertTrue(signals.price_in_band(0.5))
        self.assertTrue(signals.price_in_band(0.10))
        self.assertTrue(signals.price_in_band(0.90))
        self.assertFalse(signals.price_in_band(0.05))
        self.assertFalse(signals.price_in_band(0.95))

    def test_drawdown_and_guard(self):
        self.assertAlmostEqual(signals.max_drawdown([1.0, 1.2, 0.9, 1.3]), 0.25)
        self.assertEqual(signals.drawdown_guard([0.5, 0.51, 0.52], 0.10, 0.35), 1.0)
        self.assertEqual(signals.drawdown_guard([1.0, 0.5], 0.10, 0.35), 0.0)
        g = signals.drawdown_guard([1.0, 0.8], 0.10, 0.35)
        self.assertGreater(g, 0.0)
        self.assertLess(g, 1.0)

    def test_position_target_zero_outside_band(self):
        self.assertEqual(signals.position_target(1.0, 0.3, 100000.0, 0.02), 0.0)
        self.assertEqual(signals.position_target(1.0, 0.3, 100000.0, 0.99), 0.0)

    def test_position_target_zero_below_threshold(self):
        self.assertEqual(signals.position_target(0.01, 0.3, 100000.0, 0.5), 0.0)

    def test_position_target_bounded(self):
        t = signals.position_target(1.0, 0.3, 100000.0, 0.5, max_weight=0.10)
        self.assertGreater(t, 0.0)
        self.assertLessEqual(t, 10000.0)

    def test_tranche_notional(self):
        self.assertAlmostEqual(signals.tranche_notional(10000.0, 0), 5000.0)
        self.assertAlmostEqual(signals.tranche_notional(10000.0, 1), 5000.0)
        self.assertEqual(signals.tranche_notional(10000.0, 2), 0.0)


class TestRisk(unittest.TestCase):
    def test_allowed_notional_gross_cap(self):
        self.assertAlmostEqual(risk.allowed_notional(100000.0, 0.0, 0.5), 10000.0)
        self.assertAlmostEqual(risk.allowed_notional(100000.0, 58000.0, 0.5), 2000.0)
        self.assertEqual(risk.allowed_notional(100000.0, 60000.0, 0.5), 0.0)

    def test_should_exit(self):
        self.assertEqual(risk.should_exit(0.5, 0.39), "stop_loss")
        self.assertEqual(risk.should_exit(0.5, 0.76), "take_profit")
        self.assertIsNone(risk.should_exit(0.5, 0.52))

    def test_clamp_weight(self):
        self.assertEqual(risk.clamp_weight(0.9), risk.MAX_SINGLE_WEIGHT)
        self.assertEqual(risk.clamp_weight(-0.1), 0.0)


class TestPolymarketSymbol(unittest.TestCase):
    def test_symbol_short_slug(self):
        s = polymarket.contract_symbol("will-x-happen", "YES", "123")
        self.assertEqual(s, "WILL_X_HAPPEN_YES.POLYMARKET")

    def test_symbol_truncation_is_deterministic(self):
        slug = "a" * 100
        a = polymarket.contract_symbol(slug, "YES", "token-1")
        b = polymarket.contract_symbol(slug, "YES", "token-1")
        c = polymarket.contract_symbol(slug, "YES", "token-2")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertTrue(a.endswith("_YES.POLYMARKET"))
        self.assertLessEqual(len(a), 64 + len("_YES.POLYMARKET"))

    def test_symbol_no_side(self):
        s = polymarket.contract_symbol("my-market", "NO", "123")
        self.assertTrue(s.endswith("_NO.POLYMARKET"))


if __name__ == "__main__":
    unittest.main()

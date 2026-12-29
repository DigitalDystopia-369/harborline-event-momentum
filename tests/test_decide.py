"""Unit tests for the predictions decision function in strategy/bot.py (no network)."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategy import bot, risk

UP = [0.30 * (1.002 ** i) for i in range(80)]
DOWN = [0.60 * (0.998 ** i) for i in range(80)]
FLAT = [0.50] * 80


class TestDecide(unittest.TestCase):
    def test_buys_uptrend_in_band(self):
        history = {"A_YES.POLYMARKET": UP, "B_YES.POLYMARKET": DOWN, "C_YES.POLYMARKET": FLAT}
        intents = bot.decide({}, history, 100_000.0, {})
        syms = [i["symbol"] for i in intents]
        self.assertIn("A_YES.POLYMARKET", syms)
        self.assertNotIn("B_YES.POLYMARKET", syms)
        self.assertNotIn("C_YES.POLYMARKET", syms)
        self.assertTrue(all(i["action"] == "buy" for i in intents))
        self.assertEqual(intents[0]["position_effect"], "open")

    def test_respects_max_names(self):
        history = {f"S{i}_YES.POLYMARKET": UP for i in range(12)}
        intents = bot.decide({}, history, 100_000.0, {})
        self.assertEqual(len(intents), risk.MAX_NAMES)

    def test_total_notional_within_gross_cap(self):
        history = {f"S{i}_YES.POLYMARKET": UP for i in range(12)}
        intents = bot.decide({}, history, 100_000.0, {})
        self.assertLessEqual(sum(i["notional"] for i in intents), 100_000.0 * risk.MAX_GROSS_EXPOSURE + 1e-6)

    def test_exit_stop_loss(self):
        positions = {"A_YES.POLYMARKET": {"symbol": "A_YES.POLYMARKET", "qty": "100", "mark_price": "0.30"}}
        falling = [0.50] * 79 + [0.30]
        intents = bot.decide(positions, {"A_YES.POLYMARKET": falling}, 100_000.0, {"A_YES.POLYMARKET": 0.50})
        sells = [i for i in intents if i["symbol"] == "A_YES.POLYMARKET" and i.get("close")]
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["why"], "stop_loss")
        self.assertEqual(sells[0]["action"], "sell")

    def test_exit_outside_band(self):
        positions = {"A_YES.POLYMARKET": {"symbol": "A_YES.POLYMARKET", "qty": "100", "mark_price": "0.95"}}
        rising = [0.50] * 79 + [0.95]
        intents = bot.decide(positions, {"A_YES.POLYMARKET": rising}, 100_000.0, {"A_YES.POLYMARKET": 0.95})
        sells = [i for i in intents if i["symbol"] == "A_YES.POLYMARKET" and i.get("close")]
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["why"], "outside_band")

    def test_exit_on_signal_flip(self):
        positions = {"A_YES.POLYMARKET": {"symbol": "A_YES.POLYMARKET", "qty": "100", "mark_price": str(DOWN[-1])}}
        intents = bot.decide(positions, {"A_YES.POLYMARKET": DOWN}, 100_000.0, {"A_YES.POLYMARKET": DOWN[-1]})
        sells = [i for i in intents if i["symbol"] == "A_YES.POLYMARKET" and i.get("close")]
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["why"], "signal_flip")

    def test_neutral_score_does_not_exit(self):
        # A very mild downtrend whose score sits inside the neutral band (direction 0)
        # must NOT close a long: that is hysteresis, not a reversal.
        from strategy import signals
        neutral = [0.4 * (0.9998 ** i) * (1.002 if i % 2 == 0 else 0.998) for i in range(80)]
        self.assertEqual(signals.trend_direction(signals.momentum_score(neutral, 24, 24), risk.TREND_THRESHOLD), 0)
        positions = {"A_YES.POLYMARKET": {"symbol": "A_YES.POLYMARKET", "qty": "100", "mark_price": str(neutral[-1])}}
        intents = bot.decide(positions, {"A_YES.POLYMARKET": neutral}, 100_000.0, {"A_YES.POLYMARKET": neutral[-1]})
        sells = [i for i in intents if i["symbol"] == "A_YES.POLYMARKET" and i.get("close")]
        self.assertEqual(sells, [])

    def test_no_duplicate_entry_for_held(self):
        positions = {"A_YES.POLYMARKET": {"symbol": "A_YES.POLYMARKET", "qty": "100", "mark_price": "0.40"}}
        intents = bot.decide(positions, {"A_YES.POLYMARKET": UP}, 100_000.0, {"A_YES.POLYMARKET": 0.40})
        self.assertFalse([i for i in intents if i["symbol"] == "A_YES.POLYMARKET" and not i.get("close")])

    def test_pending_symbol_is_skipped(self):
        history = {"A_YES.POLYMARKET": UP, "B_YES.POLYMARKET": UP}
        intents = bot.decide({}, history, 100_000.0, {}, pending_symbols={"A_YES.POLYMARKET"})
        self.assertEqual([i["symbol"] for i in intents], ["B_YES.POLYMARKET"])

    def test_second_tranche_after_interval(self):
        positions = {"A_YES.POLYMARKET": {"symbol": "A_YES.POLYMARKET", "qty": "100", "mark_price": str(UP[-1])}}
        ent = {"A_YES.POLYMARKET": UP[-1], "A_YES.POLYMARKET:at": 1_000_000.0}
        early = bot.decide(positions, {"A_YES.POLYMARKET": UP}, 100_000.0, ent, None, {"A_YES.POLYMARKET": 1},
                            now_ts=1_000_000.0 + 10)
        self.assertEqual(early, [])
        late = bot.decide(positions, {"A_YES.POLYMARKET": UP}, 100_000.0, ent, None, {"A_YES.POLYMARKET": 1},
                           now_ts=1_000_000.0 + bot.TRANCHE_INTERVAL_SEC + 1)
        self.assertEqual(len(late), 1)
        self.assertIn("tranche2", late[0]["why"])


if __name__ == "__main__":
    unittest.main()

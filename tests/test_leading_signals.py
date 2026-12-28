import unittest
from datetime import datetime, timezone

from monitor.leading_signals import evaluate_leading_setup


def candles_for_setup(breakout=False):
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    rows = []
    for i in range(20):
        rows.append({
            "tick_ms": now - (40-i)*60000,
            "close": 100, "high": 110, "low": 90, "volume": 5,
        })
    for i in range(20):
        rows.append({
            "tick_ms": now - (20-i)*60000,
            "close": 100.1, "high": 100.3, "low": 99.7,
            "volume": 5 if i < 15 else 10,
        })
    close = 101 if breakout else 100.2
    rows.append({
        "tick_ms": now, "close": close,
        "high": close + 0.05, "low": close - 0.05, "volume": 10,
    })
    return rows, now


class LeadingSignalTests(unittest.TestCase):
    def test_completed_breakout_is_detected_against_previous_range(self):
        candles, _ = candles_for_setup(breakout=True)
        result = evaluate_leading_setup({"candles": candles})
        self.assertEqual(result["stage"], "CONFIRMED_OR_EXTENDED")
        self.assertEqual(result["bias"], "BULLISH")
        self.assertFalse(result["early_warning"])

    def test_compression_near_resistance_can_be_early_watch_not_breakout(self):
        candles, now = candles_for_setup(breakout=False)
        context = {
            "candles": candles,
            "spot_flow": {"last_trade_ms": now, "buy_usd": 70000, "sell_usd": 20000},
            "ticker": {"observed_at_ms": now, "funding_8h": 0.0001},
            "snapshots": [{"open_interest": 100}, {"open_interest": 102}],
            "orderbook": {"observed_at_ms": now, "imbalance": 0.25},
        }
        result = evaluate_leading_setup(context)
        self.assertEqual(result["stage"], "BUILDING")
        self.assertEqual(result["bias"], "BULLISH")
        self.assertTrue(result["early_warning"])

if __name__ == "__main__":
    unittest.main()

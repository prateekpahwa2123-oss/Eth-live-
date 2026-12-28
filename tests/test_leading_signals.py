import unittest
from datetime import datetime, timezone

from monitor.leading_signals import evaluate_leading_setup


def candles_for_setup(mode="building"):
    now = (int(datetime.now(timezone.utc).timestamp() * 1000) // 60_000) * 60_000 - 60_000
    rows = []
    for i in range(20):
        rows.append({
            "tick_ms": now - (42-i)*60000,
            "close": 100, "high": 110, "low": 90, "volume": 5,
        })
    for i in range(20):
        rows.append({
            "tick_ms": now - (22-i)*60000,
            "close": 100.1, "high": 100.3, "low": 99.7,
            "volume": 5,
        })
    test_closes = {
        "building": [100.1, 100.15, 100.2],
        "accepted": [100.5, 100.6, 101.0],
        "attempt": [100.1, 100.2, 100.5],
        "failed": [100.5, 100.6, 100.1],
    }[mode]
    for i, close in enumerate(test_closes):
        rows.append({
            "tick_ms": now - (2-i)*60000,
            "close": close, "high": close + 0.05, "low": close - 0.05,
            "volume": 10 if mode != "attempt" else 5,
        })
    return rows, now


class LeadingSignalTests(unittest.TestCase):
    def test_unfinished_current_minute_cannot_confirm_a_breakout(self):
        candles, now = candles_for_setup("attempt")
        current_minute = (int(datetime.now(timezone.utc).timestamp() * 1000) // 60_000) * 60_000
        candles.append({
            "tick_ms": current_minute, "close": 102.0, "high": 102.1,
            "low": 101.9, "volume": 1000,
        })
        result = evaluate_leading_setup({"candles": candles})
        self.assertEqual(result["stage"], "BREAKOUT_ATTEMPT")
        self.assertIn("not accepted", " ".join(result["risks"]).lower())

    def test_accepted_breakout_requires_two_of_three_closes_and_volume(self):
        candles, _ = candles_for_setup("accepted")
        result = evaluate_leading_setup({"candles": candles})
        self.assertEqual(result["stage"], "CONFIRMED_OR_EXTENDED")
        self.assertEqual(result["bias"], "BULLISH")
        self.assertFalse(result["early_warning"])

    def test_single_close_outside_range_is_only_a_breakout_attempt(self):
        candles, _ = candles_for_setup("attempt")
        result = evaluate_leading_setup({"candles": candles})
        self.assertEqual(result["stage"], "BREAKOUT_ATTEMPT")
        self.assertFalse(result["early_warning"])
        self.assertTrue(any("not accepted" in x.lower() for x in result["risks"]))

    def test_rejected_breakout_is_flagged_as_failed_not_confirmed(self):
        candles, _ = candles_for_setup("failed")
        result = evaluate_leading_setup({"candles": candles})
        self.assertEqual(result["stage"], "FAILED_BREAKOUT")
        self.assertEqual(result["bias"], "BEARISH")

    def test_compression_near_resistance_can_be_early_watch_with_risk_reward(self):
        candles, now = candles_for_setup("building")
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
        self.assertEqual(result["risk_reward"]["risk_reward_ratio"], 1.0)

    def test_gapped_minute_history_is_withheld(self):
        candles, _ = candles_for_setup("accepted")
        # Keep 43 rows after deletion so the continuity guard is exercised.
        candles.insert(0, {
            "tick_ms": candles[0]["tick_ms"] - 60_000,
            "close": 100, "high": 100.1, "low": 99.9, "volume": 5,
        })
        del candles[21]
        result = evaluate_leading_setup({"candles": candles})
        self.assertEqual(result["stage"], "NO_SETUP")
        self.assertEqual(result["freshness"], "UNAVAILABLE")
        self.assertTrue(any("gaps or duplicate" in item for item in result["risks"]))

    def test_duplicate_minute_timestamp_is_withheld(self):
        candles, _ = candles_for_setup("accepted")
        candles[20]["tick_ms"] = candles[19]["tick_ms"]
        result = evaluate_leading_setup({"candles": candles})
        self.assertEqual(result["stage"], "NO_SETUP")
        self.assertTrue(any("gaps or duplicate" in item for item in result["risks"]))

if __name__ == "__main__":
    unittest.main()

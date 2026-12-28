import unittest
from datetime import datetime, timezone

from monitor.profit_protection import evaluate_profit_booking


class ProfitProtectionTests(unittest.TestCase):
    def setUp(self):
        self.now = int(datetime.now(timezone.utc).timestamp() * 1000)

    def test_no_meaningful_move_does_not_recommend_booking(self):
        last_closed = (self.now // 60_000) * 60_000 - 60_000
        candles = [
            {"tick_ms": last_closed - (39-i)*60000, "close": 2000 + i * 0.01,
             "high": 2000 + i * 0.01, "low": 1999 + i * 0.01, "volume": 10}
            for i in range(40)
        ]
        candles.append({"tick_ms": (self.now // 60_000) * 60_000, "close": 2200,
                        "high": 2201, "low": 2199, "volume": 1000})
        result = evaluate_profit_booking({"candles": candles})
        self.assertEqual(result["status"], "NO_MATERIAL_MOVE")
        self.assertEqual(result["book_percent"], 0)

    def test_multiple_distinct_weakness_clues_raise_trim_percentage(self):
        closes = [100 + i * 0.35 for i in range(31)] + [110.0, 109.7, 109.4, 109.1, 108.8]
        last_closed = (self.now // 60_000) * 60_000 - 60_000
        candles = [
            {"tick_ms": last_closed - (len(closes)-i-1)*60000, "close": price,
             "high": price + 0.1, "low": price - 0.1, "volume": 10}
            for i, price in enumerate(closes)
        ]
        context = {
            "candles": candles,
            "spot_flow": {"last_trade_ms": self.now, "buy_usd": 10000, "sell_usd": 50000},
            "orderbook": {"observed_at_ms": self.now, "imbalance": -0.35},
            "ticker": {"observed_at_ms": self.now, "funding_8h": 0.001},
            "snapshots": [{"open_interest": 100}, {"open_interest": 104}],
        }
        result = evaluate_profit_booking(context)
        self.assertEqual(result["move_direction"], "LONG")
        self.assertGreaterEqual(result["book_percent"], 30)
        self.assertLessEqual(result["remaining_position_percent"], 70)
        self.assertTrue(result["evidence"])



    def test_countertrend_prior_impulse_does_not_create_false_deceleration(self):
        from monitor.profit_protection import _impulse_is_weakening
        self.assertFalse(_impulse_is_weakening("LONG", -0.004, -0.001))
        self.assertFalse(_impulse_is_weakening("SHORT", 0.004, 0.001))

    def test_directional_impulse_deceleration_is_detected(self):
        from monitor.profit_protection import _impulse_is_weakening
        self.assertTrue(_impulse_is_weakening("LONG", 0.020, 0.001))
        self.assertTrue(_impulse_is_weakening("SHORT", -0.020, -0.001))

    def test_impulse_reversal_is_detected_for_both_directions(self):
        from monitor.profit_protection import _impulse_is_weakening
        self.assertTrue(_impulse_is_weakening("LONG", 0.010, -0.001))
        self.assertTrue(_impulse_is_weakening("SHORT", -0.010, 0.001))

    def test_gapped_candle_history_withholds_profit_protection(self):
        last_closed = (self.now // 60_000) * 60_000 - 60_000
        candles = [
            {"tick_ms": last_closed - (35-i)*60_000, "close": 100 + i * 0.1}
            for i in range(36)
        ]
        del candles[17]
        result = evaluate_profit_booking({"candles": candles})
        self.assertEqual(result["status"], "WAITING_FOR_MOVE")
        self.assertEqual(result["book_percent"], 0)
        self.assertTrue(any("gaps or duplicate" in item for item in result["warnings"]))

if __name__ == "__main__":
    unittest.main()

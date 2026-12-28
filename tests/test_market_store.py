import os
import json
import tempfile
import unittest
from datetime import datetime, timezone

from monitor.market_store import MarketStore


class SpotTradePersistenceTests(unittest.TestCase):
    def test_latest_aggregate_trade_id_tracks_incremental_cursor(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            self.assertIsNone(store.latest_spot_agg_id())
            store.save_spot_trades([
                {"a": 101, "T": 1700000000000, "p": "2000", "q": "0.5", "m": False},
                {"a": 102, "T": 1700000001000, "p": "2001", "q": "0.4", "m": True},
            ])
            self.assertEqual(store.latest_spot_agg_id(), 102)

    def test_controller_snapshot_writes_are_throttled_within_five_minute_bucket(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            now = int(datetime.now(timezone.utc).timestamp() * 1000)
            bucket = now - now % 300_000
            self.assertTrue(store.save_controller_snapshot(bucket + 1000, 2000, "NEUTRAL"))
            self.assertFalse(store.save_controller_snapshot(bucket + 30_000, 2001, "BULLISH"))
            self.assertTrue(store.save_controller_snapshot(bucket + 61_000, 2002, "BULLISH"))

    def test_controller_snapshot_evaluates_four_hour_directional_outcome(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            now = int(datetime.now(timezone.utc).timestamp() * 1000)
            observed = now - 4 * 60 * 60 * 1000 - 60_000
            target = observed + 4 * 60 * 60 * 1000
            self.assertTrue(store.save_controller_snapshot(
                observed, 2000, "BULLISH", 0.6, "MEDIUM", 3, []
            ))
            store.save_candles("ETH-PERPETUAL", "1", {
                "ticks": [target, target + 60_000],
                "open": [2090, 2100], "high": [2110, 2120],
                "low": [2080, 2090], "close": [2100, 2110],
                "volume": [50, 60],
            })
            self.assertEqual(store.evaluate_controller_snapshots(now), 1)
            summary = store.forecast_validation()["4h"]
            self.assertEqual(summary["evaluated"], 1)
            self.assertEqual(summary["directional_signals"], 1)
            self.assertEqual(summary["hit_rate"], 1.0)

    def test_orderbook_persists_price_levels_for_wall_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            store.save_orderbook("ETH-PERPETUAL", {
                "bids": [[2000, 1], [1999, 2]],
                "asks": [[2001, 1], [2002, 2]],
                "best_bid_price": 2000, "best_ask_price": 2001,
            })
            context = store.context(hours=48)
            levels = json.loads(context["orderbook"]["levels_json"])
            self.assertEqual(levels["bids"][0], [2000, 1])

    def test_latest_candle_tick_returns_incremental_cursor(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            self.assertIsNone(store.latest_candle_tick("ETH-PERPETUAL"))
            store.save_candles("ETH-PERPETUAL", "1", {
                "ticks": [60000, 120000],
                "open": [2000, 2001], "high": [2002, 2003],
                "low": [1999, 2000], "close": [2001, 2002],
                "volume": [10, 12],
            })
            self.assertEqual(store.latest_candle_tick("ETH-PERPETUAL"), 120000)

    def test_feed_error_preserves_last_success_timestamp(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            store.set_feed_status("sample_feed")
            with store.connect() as db:
                before = db.execute(
                    "SELECT last_success_ms FROM market_feed_status WHERE feed='sample_feed'"
                ).fetchone()["last_success_ms"]
            store.set_feed_status("sample_feed", "temporary network error")
            with store.connect() as db:
                row = db.execute(
                    "SELECT last_success_ms,last_error FROM market_feed_status WHERE feed='sample_feed'"
                ).fetchone()
            self.assertEqual(row["last_success_ms"], before)
            self.assertIn("temporary network error", row["last_error"])

    def test_liquidation_order_updates_replace_cumulative_quantity(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            event_time = int(datetime.now(timezone.utc).timestamp() * 1000)
            event = {
                "e": "forceOrder", "E": event_time,
                "o": {"s": "ETHUSDT", "S": "SELL", "i": 987,
                      "T": event_time, "ap": "2000", "z": "0.5", "q": "0.5"},
            }
            self.assertTrue(store.save_liquidation_event(event))
            event["o"]["z"] = "0.75"
            self.assertTrue(store.save_liquidation_event(event))
            context = store.context(hours=48)
            self.assertEqual(context["liquidations"]["event_count"], 1)
            self.assertEqual(context["liquidations"]["sell_usd"], 1500)
            self.assertEqual(len(context["liquidation_bins"]), 1)

    def test_spot_trade_inserts_are_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            trade = {"a": 201, "T": int(datetime.now(timezone.utc).timestamp() * 1000), "p": "2000", "q": "0.5", "m": False}
            store.save_spot_trades([trade, trade])
            self.assertEqual(store.latest_spot_agg_id(), 201)
            context = store.context(hours=48)
            self.assertEqual(context["spot_flow"]["trade_count"], 1)


    def test_controller_snapshot_does_not_use_a_late_candle_for_horizon(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            now = int(datetime.now(timezone.utc).timestamp() * 1000)
            observed = now - 4 * 60 * 60 * 1000 - 10 * 60_000
            target = observed + 4 * 60 * 60 * 1000
            self.assertTrue(store.save_controller_snapshot(observed, 2000, "BULLISH"))
            # Feed has advanced past the 4h horizon, but its first available
            # candle is five minutes late and must not be treated as a 4h result.
            store.save_candles("ETH-PERPETUAL", "1", {
                "ticks": [target + 5 * 60_000, target + 6 * 60_000],
                "open": [2100, 2110], "high": [2110, 2120],
                "low": [2090, 2100], "close": [2105, 2115],
                "volume": [50, 60],
            })
            self.assertEqual(store.evaluate_controller_snapshots(now), 0)
            self.assertEqual(store.forecast_validation()["4h"]["evaluated"], 0)


    def test_intelligence_signal_history_persists_only_state_transitions(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketStore(os.path.join(folder, "market.sqlite"))
            leading = {
                "stage": "BUILDING", "bias": "BULLISH", "early_warning": True,
                "invalidation": "Invalid below 1980",
            }
            profit = {
                "status": "HOLDING_STRENGTH", "move_direction": "LONG",
                "book_percent": 0, "weakness_score": 0,
                "note": "No weakening clues.",
            }
            self.assertEqual(store.record_intelligence_signals(leading, profit, now_ms=1000), 2)
            # Same state on the next 15-second dashboard refresh adds no duplicates.
            self.assertEqual(store.record_intelligence_signals(leading, profit, now_ms=16000), 0)
            leading["stage"] = "BREAKOUT_ATTEMPT"
            self.assertEqual(store.record_intelligence_signals(leading, profit, now_ms=31000), 1)
            history = store.get_intelligence_signal_history(10)
            self.assertEqual(len(history), 3)
            self.assertEqual(history[0]["state"], "BREAKOUT_ATTEMPT")
            self.assertEqual(history[0]["severity"], "WARNING")
            self.assertEqual({row["signal_type"] for row in history},
                             {"EARLY_BREAKOUT", "PROFIT_PROTECTION"})


if __name__ == "__main__":
    unittest.main()

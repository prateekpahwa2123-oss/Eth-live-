import os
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


if __name__ == "__main__":
    unittest.main()

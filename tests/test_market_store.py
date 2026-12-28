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

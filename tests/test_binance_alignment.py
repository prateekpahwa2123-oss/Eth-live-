import os
import tempfile
import time
import unittest

from monitor.market_store import MarketStore


class BinanceSpotFuturesAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = MarketStore(os.path.join(self.folder.name, "market.sqlite"))
        self.now = int(time.time() * 1000)

    def tearDown(self):
        self.folder.cleanup()

    def test_spot_and_futures_buy_aggressors_align_on_same_window(self):
        stamp = self.now - 5000
        self.store.save_spot_trades([
            {"a": 1, "T": stamp, "p": "2000", "q": "1", "quoteQty": "2000", "m": False},
            {"a": 2, "T": stamp, "p": "2000", "q": "0.2", "quoteQty": "400", "m": True},
        ])
        self.store.save_futures_trades([
            {"a": 11, "T": stamp, "p": "2000", "q": "0.8", "m": False},
            {"a": 12, "T": stamp, "p": "2000", "q": "0.1", "m": True},
        ])
        context = self.store.context(hours=1)
        aligned = context["spot_futures_alignment"]["5m"]
        self.assertEqual(aligned["alignment"], "ALIGNED_BUYING")
        self.assertEqual(aligned["spot"]["buy_usd"], 2000)
        self.assertEqual(aligned["futures"]["buy_usd"], 1600)
        self.assertEqual(context["futures_flow"]["trade_count"], 2)

    def test_opposite_net_aggressor_flow_is_reported_as_divergence(self):
        stamp = self.now - 5000
        self.store.save_spot_trades([
            {"a": 1, "T": stamp, "p": "2000", "q": "0.1", "quoteQty": "200", "m": False},
            {"a": 2, "T": stamp, "p": "2000", "q": "1", "quoteQty": "2000", "m": True},
        ])
        self.store.save_futures_trades([
            {"a": 11, "T": stamp, "p": "2000", "q": "1", "m": False},
            {"a": 12, "T": stamp, "p": "2000", "q": "0.1", "m": True},
        ])
        context = self.store.context(hours=1)
        self.assertEqual(context["spot_futures_alignment"]["5m"]["alignment"], "DIVERGENCE")

    def test_alignment_withholds_stale_or_missing_venue_data(self):
        stamp = self.now - 5000
        self.store.save_spot_trades([
            {"a": 1, "T": stamp, "p": "2000", "q": "1", "quoteQty": "2000", "m": False},
        ])
        context = self.store.context(hours=1)
        self.assertEqual(context["spot_futures_alignment"]["5m"]["alignment"], "INSUFFICIENT_FRESH_DATA")


if __name__ == "__main__":
    unittest.main()

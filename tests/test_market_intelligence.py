import unittest
from datetime import datetime, timezone

from monitor.market_intelligence import (
    analyze_technical, analyze_liquidity, analyze_futures, build_market_reports
)


def now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


class MarketSpecialistTests(unittest.TestCase):
    def test_technical_requires_fresh_candles(self):
        self.assertEqual(analyze_technical({"candles": []})["status"], "INSUFFICIENT_DATA")

    def test_technical_scores_a_rising_market(self):
        candles = []
        base = now_ms() - 80 * 60_000
        for i in range(80):
            close = 2000 + i * 2
            candles.append({"tick_ms": base + i * 60_000, "close": close})
        report = analyze_technical({"candles": candles})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "BULLISH STRUCTURE")

    def test_liquidity_uses_fresh_depth_not_missing_data(self):
        report = analyze_liquidity({"orderbook": {
            "observed_at_ms": now_ms(), "bid_depth_usd": 200000,
            "ask_depth_usd": 100000, "imbalance": 1/3, "spread_bps": 2
        }})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "BID DEPTH HEAVIER")

    def test_futures_requires_fresh_ticker(self):
        self.assertEqual(analyze_futures({})["status"], "INSUFFICIENT_DATA")

    def test_market_report_set_has_three_independent_modules(self):
        reports = build_market_reports({})
        self.assertEqual(set(reports), {"technical", "liquidity", "futures"})
        self.assertTrue(all(x["status"] == "INSUFFICIENT_DATA" for x in reports.values()))


if __name__ == "__main__":
    unittest.main()

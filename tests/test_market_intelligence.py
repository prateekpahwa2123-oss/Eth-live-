import unittest
from datetime import datetime, timezone

from monitor.market_intelligence import (
    analyze_technical, analyze_liquidity, analyze_futures, build_market_reports, technical_snapshot
)


def now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


class MarketSpecialistTests(unittest.TestCase):
    def test_technical_requires_fresh_candles(self):
        self.assertEqual(analyze_technical({"candles": []})["status"], "INSUFFICIENT_DATA")

    def test_technical_scores_a_rising_market_across_timeframes(self):
        candles = []
        base = now_ms() - 999 * 60_000
        for i in range(1000):
            close = 2000 + i * 0.2
            candles.append({
                "tick_ms": base + i * 60_000, "open": close - 0.1,
                "high": close + 0.2, "low": close - 0.2,
                "close": close, "volume": 10,
            })
        report = analyze_technical({"candles": candles})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "BULLISH MULTI-TF")
        snapshot = technical_snapshot({"candles": candles})
        self.assertEqual([x["timeframe"] for x in snapshot["timeframes"]], ["1m", "5m", "15m"])
        self.assertIsNotNone(snapshot["vwap_24h"])

    def test_liquidity_uses_fresh_depth_not_missing_data(self):
        report = analyze_liquidity({"orderbook": {
            "observed_at_ms": now_ms(), "bid_depth_usd": 200000,
            "ask_depth_usd": 100000, "imbalance": 1/3, "spread_bps": 2
        }})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "BID DEPTH HEAVIER")

    def test_spot_cvd_is_partial_and_discloses_missing_etf_flows(self):
        from monitor.market_intelligence import analyze_spot_macro
        report = analyze_spot_macro({"spot_flow": {
            "last_trade_ms": now_ms(), "buy_usd": 70000,
            "sell_usd": 30000, "trade_count": 100
        }})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "BUY-AGGRESSOR SPOT")
        self.assertTrue(any("ETF flows" in x for x in report["limitations"]))

    def test_futures_requires_fresh_ticker(self):
        self.assertEqual(analyze_futures({})["status"], "INSUFFICIENT_DATA")

    def test_market_report_set_has_three_independent_modules(self):
        reports = build_market_reports({})
        self.assertEqual(set(reports), {"technical", "liquidity", "futures", "spot_macro"})
        self.assertTrue(all(x["status"] == "INSUFFICIENT_DATA" for x in reports.values()))


if __name__ == "__main__":
    unittest.main()

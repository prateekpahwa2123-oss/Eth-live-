import unittest

from monitor.intelligence import build_intelligence, analyze_trade_flow, analyze_options_positioning, analyze_volatility
from monitor.market_intelligence import analyze_spot_macro
from datetime import datetime, timezone


def now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


class IntelligenceTests(unittest.TestCase):
    def test_missing_independent_feeds_prevent_verdict(self):
        result = build_intelligence([], [], [])
        self.assertEqual(result["verdict"], "NO RELIABLE SIGNAL")
        self.assertEqual(result["confidence"], "LOW")
        self.assertIn("Technical analysis", result["missing_critical_feeds"])

    def test_unresolved_specialist_conflict_vetoes_directional_verdict(self):
        from unittest.mock import patch
        conflict = {
            "report": {
                "agent": "Independent risk & verification",
                "status": "CONFLICT",
                "bias": "CONFLICTS DETECTED",
                "score": 0.0,
                "evidence": ["Unresolved specialist disagreement"],
                "limitations": [],
            },
            "challenges": [{"resolution": "UNRESOLVED"}],
            "independent_domains_reviewed": [],
            "specialists_reviewed": [],
        }
        with patch("monitor.intelligence.review_specialists", return_value=conflict):
            result = build_intelligence([], [], [])
        self.assertEqual(result["verdict"], "NO RELIABLE SIGNAL")
        self.assertEqual(result["confidence"], "LOW")
        self.assertIn("Unresolved specialist challenges", result["reason"])

    def test_trade_flow_reports_aggressor_share_without_claiming_position_opening(self):
        result = analyze_trade_flow([
            {"direction": "buy", "usd_size": 3000, "trade_timestamp": now_ms()},
            {"direction": "sell", "usd_size": 1000, "trade_timestamp": now_ms()},
        ])
        self.assertEqual(result["bias"], "BUY AGGRESSOR")
        self.assertTrue(any("not proof" in x.lower() for x in result["limitations"]))


    def test_spot_tape_does_not_claim_unavailable_macro_confirmation(self):
        from datetime import datetime, timezone
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        candles = [{"tick_ms": now - (80-i)*60000, "close": 2000+i} for i in range(80)]
        context = {
            "candles": candles,
            "orderbook": {"observed_at_ms": now, "bid_depth_usd": 200000,
                          "ask_depth_usd": 100000, "imbalance": 0.33, "spread_bps": 2},
            "ticker": {"observed_at_ms": now, "mark_price": 2001, "index_price": 2000,
                       "funding_8h": 0.0001, "open_interest": 100},
            "snapshots": [{"open_interest": 100}, {"open_interest": 101}],
            "spot_flow": {"last_trade_ms": now, "buy_usd": 70000,
                          "sell_usd": 30000, "trade_count": 100},
        }
        result = build_intelligence([], [], [], context)
        self.assertNotIn("ETF / exchange-flow / macro confirmation", result["missing_critical_feeds"])
        self.assertTrue(any("ETF flows" in limitation for report in result["reports"]
                            for limitation in report["limitations"]))

    def test_unintegrated_optional_macro_feeds_are_not_permanent_hard_gate(self):
        from datetime import datetime, timezone
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        base = (now // 60_000) * 60_000 - 330 * 60_000
        candles = [
            {"tick_ms": base + i*60000, "open": 2000+i, "high": 2001+i,
             "low": 1999+i, "close": 2000+i, "volume": 1000}
            for i in range(330)
        ]
        context = {
            "candles": candles,
            "ticker": {"observed_at_ms": now, "mark_price": 2081,
                       "index_price": 2080, "funding_8h": -0.0001},
            "snapshots": [{"open_interest": 100}, {"open_interest": 102}],
            "spot_flow": {"last_trade_ms": now, "buy_usd": 70000,
                          "sell_usd": 30000, "trade_count": 100},
        }
        result = build_intelligence([], [], [], context)
        self.assertNotIn("ETF / exchange-flow / macro confirmation",
                         result["missing_critical_feeds"])
        self.assertEqual(result["independent_domains"], 3)
        self.assertNotEqual(result["verdict"], "NO RELIABLE SIGNAL")

    def test_btc_correlation_alone_does_not_satisfy_spot_confirmation(self):
        from datetime import datetime, timezone
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        candles = [{"tick_ms": now - (61-i)*60000, "close": 2000+i} for i in range(61)]
        btc_candles = [{"tick_ms": now - (61-i)*60000, "close": 60000+i*10} for i in range(61)]
        report = analyze_spot_macro({"candles": candles, "btc_candles": btc_candles})
        self.assertEqual(report["status"], "INSUFFICIENT_DATA")
        self.assertTrue(any("correlation" in item.lower() for item in report["evidence"]))

    def test_options_oi_change_is_weighted_by_starting_open_interest(self):
        instruments = [
            {"instrument": "ETH-30DEC26-2000-C", "option_type": "C"},
            {"instrument": "ETH-30DEC26-2100-C", "option_type": "C"},
        ]
        history = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now_ms() - 60_000, "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now_ms(), "open_interest": 200, "mark_iv": 51},
            {"instrument": "ETH-30DEC26-2100-C", "observed_at_ms": now_ms() - 60_000, "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2100-C", "observed_at_ms": now_ms(), "open_interest": 100, "mark_iv": 50},
        ]
        report = analyze_options_positioning(instruments, [], history)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertTrue(any("Aggregate call OI change proxy: +50.00%" in x for x in report["evidence"]))

    def test_stale_iv_snapshots_do_not_create_volatility_signal(self):
        stale = now_ms() - 10 * 60 * 1000
        history = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": stale - 60_000, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": stale, "mark_iv": 58},
        ]
        report = analyze_volatility(history)
        self.assertEqual(report["status"], "INSUFFICIENT_DATA")

    def test_stale_option_prints_do_not_create_trade_flow_signal(self):
        stale = now_ms() - 2 * 60 * 60 * 1000
        report = analyze_trade_flow([
            {"direction": "buy", "usd_size": 90000, "trade_timestamp": stale},
        ])
        self.assertEqual(report["status"], "INSUFFICIENT_DATA")

    def test_stale_option_oi_history_does_not_create_positioning_signal(self):
        stale = now_ms() - 10 * 60 * 1000
        instruments = [{"instrument": "ETH-30DEC26-2000-C", "option_type": "C"}]
        history = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": stale - 60_000, "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": stale, "open_interest": 200, "mark_iv": 55},
        ]
        report = analyze_options_positioning(instruments, [], history)
        self.assertEqual(report["status"], "INSUFFICIENT_DATA")

    def test_options_only_does_not_create_directional_controller_verdict(self):
        result = build_intelligence(
            [{"instrument": "ETH-01JAN27-3000-C", "option_type": "C"}],
            [{"instrument": "ETH-01JAN27-3000-C", "direction": "buy", "usd_size": 1000}],
            [],
        )
        self.assertEqual(result["verdict"], "NO RELIABLE SIGNAL")


    def test_controller_exposes_eight_specialists_plus_independent_review(self):
        result = build_intelligence([], [], [])
        names = {report["agent"] for report in result["reports"]}
        expected_specialists = {
            "Options positioning", "Trade flow", "Technical analysis",
            "Liquidity intelligence", "Futures & leverage", "Volatility",
            "Spot & macro", "Liquidation intelligence",
        }
        self.assertTrue(expected_specialists.issubset(names))
        self.assertIn("Independent risk & verification", names)
        self.assertEqual(len(expected_specialists), 8)


    def test_controller_returns_early_warning_and_profit_protection_results(self):
        result = build_intelligence([], [], [])
        self.assertIn("leading_signal", result)
        self.assertIn("profit_booking", result)
        self.assertIn("stage", result["leading_signal"])
        self.assertIn("book_percent", result["profit_booking"])


if __name__ == "__main__":
    unittest.main()

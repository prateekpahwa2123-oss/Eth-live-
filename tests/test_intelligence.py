import unittest

from monitor.intelligence import build_intelligence, analyze_trade_flow


class IntelligenceTests(unittest.TestCase):
    def test_missing_independent_feeds_prevent_verdict(self):
        result = build_intelligence([], [], [])
        self.assertEqual(result["verdict"], "NO RELIABLE SIGNAL")
        self.assertEqual(result["confidence"], "LOW")
        self.assertIn("Technical analysis", result["missing_critical_feeds"])

    def test_trade_flow_reports_aggressor_share_without_claiming_position_opening(self):
        result = analyze_trade_flow([
            {"direction": "buy", "usd_size": 3000},
            {"direction": "sell", "usd_size": 1000},
        ])
        self.assertEqual(result["bias"], "BUY AGGRESSOR")
        self.assertTrue(any("not proof" in x.lower() for x in result["limitations"]))

    def test_options_only_does_not_create_directional_controller_verdict(self):
        result = build_intelligence(
            [{"instrument": "ETH-01JAN27-3000-C", "option_type": "C"}],
            [{"instrument": "ETH-01JAN27-3000-C", "direction": "buy", "usd_size": 1000}],
            [],
        )
        self.assertEqual(result["verdict"], "NO RELIABLE SIGNAL")


if __name__ == "__main__":
    unittest.main()

import unittest

from monitor.options_analytics import max_pain_by_expiry, volatility_surface_by_expiry, gamma_concentration_by_strike


class OptionsAnalyticsTests(unittest.TestCase):
    def test_max_pain_and_put_call_ratio_are_calculated_per_expiry(self):
        rows = [
            {"expiry": "30DEC26", "strike": 100, "option_type": "C", "open_interest": 10},
            {"expiry": "30DEC26", "strike": 110, "option_type": "C", "open_interest": 10},
            {"expiry": "30DEC26", "strike": 90, "option_type": "P", "open_interest": 10},
            {"expiry": "30DEC26", "strike": 100, "option_type": "P", "open_interest": 10},
            {"expiry": "06JAN27", "strike": 100, "option_type": "C", "open_interest": 0},
        ]
        result = max_pain_by_expiry(rows, spot=105)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["max_pain_strike"], 100)
        self.assertEqual(result[0]["put_call_oi_ratio"], 1)
        self.assertAlmostEqual(result[0]["distance_pct"], (100 / 105 - 1) * 100)

    def test_volatility_surface_uses_nearest_delta_contracts(self):
        rows = [
            {"expiry": "30DEC26", "option_type": "C", "delta": 0.49, "mark_iv": 50},
            {"expiry": "30DEC26", "option_type": "P", "delta": -0.51, "mark_iv": 52},
            {"expiry": "30DEC26", "option_type": "C", "delta": 0.26, "mark_iv": 55},
            {"expiry": "30DEC26", "option_type": "P", "delta": -0.24, "mark_iv": 60},
        ]
        result = volatility_surface_by_expiry(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["atm_iv"], 51)
        self.assertEqual(result[0]["risk_reversal_25d"], -5)

    def test_gamma_concentration_is_unsigned_and_ranked(self):
        rows = [
            {"expiry": "30DEC26", "strike": 2000, "option_type": "C", "open_interest": 10, "gamma": 0.1},
            {"expiry": "30DEC26", "strike": 2000, "option_type": "P", "open_interest": 5, "gamma": 0.2},
            {"expiry": "30DEC26", "strike": 2100, "option_type": "C", "open_interest": 20, "gamma": 0.05},
        ]
        result = gamma_concentration_by_strike(rows, spot=2000)
        self.assertEqual(result[0]["strike"], 2000)
        self.assertEqual(result[0]["total_gamma_oi"], 2.0)
        self.assertEqual(result[0]["distance_pct"], 0.0)

    def test_empty_invalid_or_one_sided_chain_returns_no_estimate(self):
        self.assertEqual(max_pain_by_expiry([], spot=2000), [])
        self.assertEqual(max_pain_by_expiry([
            {"expiry": "30DEC26", "strike": "bad", "option_type": "C", "open_interest": 5}
        ]), [])
        self.assertEqual(max_pain_by_expiry([
            {"expiry": "30DEC26", "strike": 100, "option_type": "C", "open_interest": 5}
        ]), [])


if __name__ == "__main__":
    unittest.main()

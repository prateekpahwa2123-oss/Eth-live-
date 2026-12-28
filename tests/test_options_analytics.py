import unittest
from datetime import datetime, timezone

from monitor.options_analytics import max_pain_by_expiry, volatility_surface_by_expiry, gamma_concentration_by_strike, rank_strike_flow, summarize_contract_history


def now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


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


    def test_strike_flow_combines_aggressor_oi_and_iv_without_claiming_opening_side(self):
        instruments = [{
            "instrument": "ETH-30DEC26-2000-C", "expiry": "30DEC26",
            "strike": 2000, "option_type": "C",
        }]
        activity = [{
            "instrument": "ETH-30DEC26-2000-C",
            "buy_usd": 80000, "sell_usd": 20000,
        }]
        now = now_ms()
        history = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now - 60_000,
             "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now,
             "open_interest": 110, "mark_iv": 53},
        ]
        rows = rank_strike_flow(instruments, activity, history, spot=1980)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["signal"], "OI BUILD · BUY AGGRESSOR DOMINANT")
        self.assertEqual(rows[0]["buy_aggressor_share_pct"], 80)
        self.assertAlmostEqual(rows[0]["oi_change_pct"], 10)
        self.assertEqual(rows[0]["iv_change"], 3)
        self.assertNotIn("buyer", rows[0]["signal"].lower())
        self.assertEqual(rows[0]["evidence_quality"], "STRONG OBSERVATIONAL EVIDENCE")

    def test_strike_flow_ignores_stale_and_future_oi_iv_history(self):
        now = now_ms()
        instrument = [{"instrument": "ETH-30DEC26-2000-C", "expiry": "30DEC26",
                       "strike": 2000, "option_type": "C"}]
        activity = [{"instrument": "ETH-30DEC26-2000-C", "buy_usd": 80000, "sell_usd": 20000}]
        stale = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now - 2 * 60 * 60 * 1000,
             "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now - 2 * 60 * 60 * 1000 + 60_000,
             "open_interest": 110, "mark_iv": 53},
        ]
        future = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now - 60_000,
             "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now + 60_000,
             "open_interest": 110, "mark_iv": 53},
        ]
        for history in (stale, future):
            rows = rank_strike_flow(instrument, activity, history, spot=2000)
            self.assertEqual(rows[0]["signal"], "FLOW ONLY · OI HISTORY INSUFFICIENT")
            self.assertIsNone(rows[0]["oi_change_pct"])
            self.assertIsNone(rows[0]["iv_change"])

    def test_strike_flow_marks_missing_oi_history_as_flow_only(self):
        rows = rank_strike_flow(
            [{"instrument": "ETH-30DEC26-2000-P", "expiry": "30DEC26",
              "strike": 2000, "option_type": "P"}],
            [{"instrument": "ETH-30DEC26-2000-P", "buy_usd": 1000, "sell_usd": 0}],
            [], spot=2000,
        )
        self.assertEqual(rows[0]["signal"], "FLOW ONLY · OI HISTORY INSUFFICIENT")
        self.assertEqual(rows[0]["evidence_quality"], "LOW")


    def test_dashboard_history_summary_uses_only_fresh_oi_and_iv_samples(self):
        now = now_ms()
        history = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now - 2 * 60 * 60 * 1000,
             "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now - 60_000,
             "open_interest": 110, "mark_iv": 53},
            {"instrument": "ETH-30DEC26-2000-P", "observed_at_ms": now - 60_000,
             "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-P", "observed_at_ms": now,
             "open_interest": 110, "mark_iv": 53},
        ]
        rows = {row["instrument"]: row for row in summarize_contract_history(history)}
        self.assertIsNone(rows["ETH-30DEC26-2000-C"]["oi_change"])
        self.assertIsNone(rows["ETH-30DEC26-2000-C"]["iv_change"])
        self.assertEqual(rows["ETH-30DEC26-2000-P"]["oi_change"], 10)
        self.assertEqual(rows["ETH-30DEC26-2000-P"]["oi_change_pct"], 10)
        self.assertEqual(rows["ETH-30DEC26-2000-P"]["iv_change"], 3)

    def test_dashboard_history_summary_rejects_future_samples(self):
        now = now_ms()
        history = [
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now - 60_000,
             "open_interest": 100, "mark_iv": 50},
            {"instrument": "ETH-30DEC26-2000-C", "observed_at_ms": now + 60_000,
             "open_interest": 110, "mark_iv": 53},
        ]
        rows = summarize_contract_history(history)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["oi_change"])
        self.assertIsNone(rows[0]["iv_change"])


if __name__ == "__main__":
    unittest.main()

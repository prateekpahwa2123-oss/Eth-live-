import unittest
import json
from datetime import datetime, timezone

from monitor.market_intelligence import _recent_oi_snapshots
from monitor.leading_signals import _recent_oi_snapshots as _recent_leading_oi_snapshots
from monitor.profit_protection import _recent_oi_snapshots as _recent_profit_oi_snapshots
from monitor.market_intelligence import (
    analyze_technical, analyze_liquidity, analyze_futures, build_market_reports, technical_snapshot, _swing_levels, analyze_liquidations
)


def now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


class MarketSpecialistTests(unittest.TestCase):
    def test_swing_levels_find_local_pivot_support_and_resistance(self):
        values = [10, 12, 14, 12, 10, 8, 10, 12, 14, 12, 10]
        candles = [{"high": value + 1, "low": value - 1} for value in values]
        support, resistance = _swing_levels(candles, spot=11, window=2)
        self.assertEqual(support, [7.0])
        self.assertEqual(resistance, [15.0])

    def test_technical_requires_fresh_candles(self):
        self.assertEqual(analyze_technical({"candles": []})["status"], "INSUFFICIENT_DATA")

    def test_technical_snapshot_ignores_unfinished_current_minute(self):
        current_minute = (now_ms() // 60_000) * 60_000
        base = current_minute - 80 * 60_000
        candles = [
            {"tick_ms": base + i * 60_000, "close": 2000 + i,
             "high": 2001 + i, "low": 1999 + i, "volume": 10}
            for i in range(80)
        ]
        candles.append({
            "tick_ms": current_minute, "close": 9999,
            "high": 10000, "low": 9998, "volume": 10000,
        })
        snapshot = technical_snapshot({"candles": candles})
        self.assertEqual(snapshot["candle_count_1m"], 80)
        self.assertEqual(snapshot["latest_close"], 2079)
        self.assertTrue(snapshot["fresh"])

    def test_technical_scores_a_rising_market_across_timeframes(self):
        candles = []
        base = (now_ms() // 60_000) * 60_000 - 999 * 60_000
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

    def test_technical_timeframes_withhold_gapped_recent_candles(self):
        candles = []
        base = now_ms() - 999 * 60_000
        for i in range(1000):
            close = 2000 + i * 0.2
            candles.append({
                "tick_ms": base + i * 60_000, "open": close - 0.1,
                "high": close + 0.2, "low": close - 0.2,
                "close": close, "volume": 10,
            })
        # Remove a minute from the recent indicator window.
        del candles[-50]
        snapshot = technical_snapshot({"candles": candles})
        self.assertTrue(all(x["status"] == "INSUFFICIENT_DATA"
                            for x in snapshot["timeframes"]))

    def test_liquidity_uses_fresh_depth_and_flags_large_book_walls(self):
        levels = {
            "bids": [[2000, 0.1], [1999, 0.1], [1998, 6]],
            "asks": [[2001, 0.1], [2002, 0.1], [2003, 6]],
        }
        report = analyze_liquidity({"orderbook": {
            "observed_at_ms": now_ms(), "bid_depth_usd": 200000,
            "ask_depth_usd": 100000, "imbalance": 1/3, "spread_bps": 2,
            "levels_json": json.dumps(levels),
        }})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "BID DEPTH HEAVIER")
        self.assertTrue(any("Large bid wall" in x for x in report["evidence"]))
        self.assertTrue(any("Large ask wall" in x for x in report["evidence"]))

    def test_spot_cvd_is_partial_and_discloses_missing_etf_flows(self):
        from monitor.market_intelligence import analyze_spot_macro
        report = analyze_spot_macro({"spot_flow": {
            "last_trade_ms": now_ms(), "buy_usd": 70000,
            "sell_usd": 30000, "trade_count": 100
        }})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "BUY-AGGRESSOR SPOT")
        self.assertTrue(any("ETF flows" in x for x in report["limitations"]))

    def test_spot_macro_adds_fresh_btc_eth_return_correlation(self):
        from monitor.market_intelligence import analyze_spot_macro
        base = now_ms() - 99 * 60_000
        eth, btc = [], []
        for i in range(100):
            close = 2000 + i * 1.7 + (i % 4) * 0.2
            tick = base + i * 60_000
            eth.append({"tick_ms": tick, "close": close})
            btc.append({"tick_ms": tick, "close": close * 30})
        report = analyze_spot_macro({"candles": eth, "btc_candles": btc})
        self.assertEqual(report["status"], "INSUFFICIENT_DATA")
        self.assertTrue(any("BTC/ETH 1m return correlation" in x for x in report["evidence"]))
        self.assertTrue(any("not a directional ETH signal" in x for x in report["limitations"]))

    def test_liquidation_tape_is_descriptive_not_directional_score(self):
        report = analyze_liquidations({"liquidations": {
            "last_event_ms": now_ms(), "buy_usd": 80000,
            "sell_usd": 20000, "event_count": 10,
        }})
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["bias"], "SHORT LIQUIDATIONS DOMINANT")
        self.assertEqual(report["score"], 0.0)

    def test_futures_requires_fresh_ticker(self):
        self.assertEqual(analyze_futures({})["status"], "INSUFFICIENT_DATA")

    def test_futures_oi_window_rejects_stale_and_future_snapshots(self):
        now = now_ms()
        stale = [{"observed_at_ms": now - 2 * 60 * 60 * 1000, "open_interest": 100},
                 {"observed_at_ms": now - 2 * 60 * 60 * 1000 + 60_000, "open_interest": 120}]
        future = [{"observed_at_ms": now - 60_000, "open_interest": 100},
                  {"observed_at_ms": now + 60_000, "open_interest": 120}]
        self.assertEqual(_recent_oi_snapshots(stale), [])
        self.assertEqual(_recent_oi_snapshots(future), [])
        self.assertEqual(_recent_leading_oi_snapshots(stale), [])
        self.assertEqual(_recent_profit_oi_snapshots(stale), [])

    def test_futures_oi_window_keeps_recent_comparable_snapshots(self):
        now = now_ms()
        rows = [{"observed_at_ms": now - 10 * 60_000, "open_interest": 100},
                {"observed_at_ms": now - 60_000, "open_interest": 102}]
        self.assertEqual(len(_recent_oi_snapshots(rows)), 2)
        self.assertEqual(len(_recent_leading_oi_snapshots(rows)), 2)
        self.assertEqual(len(_recent_profit_oi_snapshots(rows)), 2)

    def test_stale_independent_market_feeds_are_not_usable(self):
        from monitor.market_intelligence import analyze_spot_macro
        stale = now_ms() - 10 * 60 * 1000
        self.assertEqual(analyze_liquidity({"orderbook": {
            "observed_at_ms": stale, "bid_depth_usd": 200000,
            "ask_depth_usd": 100000, "imbalance": 0.33, "spread_bps": 2,
        }})["status"], "INSUFFICIENT_DATA")
        self.assertEqual(analyze_futures({"ticker": {
            "observed_at_ms": stale, "mark_price": 2000,
            "index_price": 1999, "funding_8h": 0.0001,
        }, "snapshots": [
            {"observed_at_ms": stale - 60_000, "open_interest": 100},
            {"observed_at_ms": stale, "open_interest": 110},
        ]})["status"], "INSUFFICIENT_DATA")
        self.assertEqual(analyze_spot_macro({"spot_flow": {
            "last_trade_ms": stale, "buy_usd": 90000,
            "sell_usd": 10000, "trade_count": 100,
        }})["status"], "INSUFFICIENT_DATA")
        self.assertEqual(analyze_liquidations({"liquidations": {
            "last_event_ms": stale, "buy_usd": 90000,
            "sell_usd": 10000, "event_count": 100,
        }})["status"], "INSUFFICIENT_DATA")

    def test_market_report_set_has_expected_specialists(self):
        reports = build_market_reports({})
        self.assertEqual(set(reports), {"technical", "liquidity", "futures", "spot_macro", "liquidations"})
        self.assertTrue(all(x["status"] == "INSUFFICIENT_DATA" for x in reports.values()))


if __name__ == "__main__":
    unittest.main()

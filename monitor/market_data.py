"""Public Deribit market-data polling for ETH perpetual, depth and OHLC candles.

Uses public endpoints only; no API credentials or trading permissions are needed.
"""
import asyncio
import json
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .market_store import MarketStore

BASE = "https://www.deribit.com/api/v2/"
BINANCE_TRADES = "https://api.binance.com/api/v3/aggTrades"


def _get(method, params, timeout=8):
    url = BASE + method + "?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "ETH-Intelligence/1.0"})
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("error"):
        raise RuntimeError(str(payload["error"]))
    return payload.get("result") or {}


class PublicMarketPoller:
    def __init__(self, store=None):
        self.store = store or MarketStore()
        self.last_candle_poll = 0
        self.last_btc_candle_poll = 0

    async def _call(self, method, params):
        return await asyncio.to_thread(_get, method, params)

    async def run(self):
        while True:
            await self.poll_once()
            await asyncio.sleep(15)

    async def poll_once(self):
        try:
            def fetch_spot():
                # Bootstrap with the latest 1,000 prints, then continue from the
                # last persisted aggregate-trade ID to avoid gaps between polls.
                latest_id = self.store.latest_spot_agg_id()
                params = {"symbol": "ETHUSDT", "limit": 1000}
                if latest_id is not None:
                    params["fromId"] = int(latest_id) + 1
                collected = []
                for _ in range(5):
                    url = BINANCE_TRADES + "?" + urlencode(params)
                    request = Request(url, headers={"User-Agent": "ETH-Intelligence/1.0"})
                    with urlopen(request, timeout=8) as response:
                        batch = json.loads(response.read().decode("utf-8"))
                    if not batch:
                        break
                    collected.extend(batch)
                    if len(batch) < 1000:
                        break
                    params["fromId"] = int(batch[-1]["a"]) + 1
                return collected
            spot_trades = await asyncio.to_thread(fetch_spot)
            self.store.save_spot_trades(spot_trades)
            self.store.set_feed_status("binance_spot_trades")
        except Exception as exc:
            self.store.set_feed_status("binance_spot_trades", exc)

        jobs = [
            ("perpetual_ticker", "public/ticker", {"instrument_name": "ETH-PERPETUAL"}),
            ("orderbook", "public/get_order_book", {"instrument_name": "ETH-PERPETUAL", "depth": 20}),
            ("spot_index", "public/get_index_price", {"index_name": "eth_usd"}),
        ]
        for feed, method, params in jobs:
            try:
                result = await self._call(method, params)
                if feed == "perpetual_ticker":
                    self.store.save_ticker("ETH-PERPETUAL", result)
                elif feed == "orderbook":
                    self.store.save_orderbook("ETH-PERPETUAL", result)
                self.store.set_feed_status(feed)
            except Exception as exc:
                self.store.set_feed_status(feed, exc)

        now = int(time.time() * 1000)
        if now - self.last_btc_candle_poll >= 60_000:
            try:
                latest = self.store.latest_candle_tick("BTC-PERPETUAL", "1")
                start = int(latest) + 60_000 if latest else now - 48 * 60 * 60 * 1000
                if start < now:
                    result = await self._call("public/get_tradingview_chart_data", {
                        "instrument_name": "BTC-PERPETUAL",
                        "start_timestamp": start,
                        "end_timestamp": now,
                        "resolution": "1",
                    })
                    self.store.save_candles("BTC-PERPETUAL", "1", result)
                self.store.set_feed_status("btc_ohlc_1m")
                self.last_btc_candle_poll = now
            except Exception as exc:
                self.store.set_feed_status("btc_ohlc_1m", exc)

        if now - self.last_candle_poll >= 60_000:
            try:
                latest = self.store.latest_candle_tick("ETH-PERPETUAL", "1")
                start = int(latest) + 60_000 if latest else now - 48 * 60 * 60 * 1000
                if start < now:
                    result = await self._call("public/get_tradingview_chart_data", {
                        "instrument_name": "ETH-PERPETUAL",
                        "start_timestamp": start,
                        "end_timestamp": now,
                        "resolution": "1",
                    })
                    self.store.save_candles("ETH-PERPETUAL", "1", result)
                self.store.set_feed_status("ohlc_1m")
                self.last_candle_poll = now
            except Exception as exc:
                self.store.set_feed_status("ohlc_1m", exc)

"""Public Binance USD-M futures forced-liquidation event stream."""
import asyncio
import json

import websockets

from .market_store import MarketStore


URL = "wss://fstream.binance.com/ws/ethusdt@forceOrder"


class BinanceLiquidationMonitor:
    def __init__(self, store=None):
        self.store = store or MarketStore()

    async def run(self):
        while True:
            try:
                async with websockets.connect(
                    URL, ping_interval=20, ping_timeout=60,
                    close_timeout=5, max_size=2**20,
                ) as ws:
                    self.store.set_feed_status("binance_liquidations")
                    async for raw in ws:
                        message = json.loads(raw)
                        if not isinstance(message, dict) or message.get("e") != "forceOrder":
                            continue
                        if self.store.save_liquidation_event(message):
                            self.store.set_feed_status("binance_liquidations")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.store.set_feed_status("binance_liquidations", exc)
                await asyncio.sleep(5)

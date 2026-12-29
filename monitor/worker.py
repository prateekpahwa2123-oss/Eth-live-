import asyncio
import threading

from .engine import DeribitMonitor
from .market_data import PublicMarketPoller
from .liquidations import BinanceLiquidationMonitor
from .binance_futures import BinanceFuturesTradeMonitor
from .snapshot_worker import ControllerSnapshotWorker


async def _run_workers():
    # Keep the options websocket and independent public market-data poller alive
    # in one background event loop. Failures in either task are logged by its loop.
    await asyncio.gather(
        DeribitMonitor().run(),
        PublicMarketPoller().run(),
        BinanceLiquidationMonitor().run(),
        BinanceFuturesTradeMonitor().run(),
        ControllerSnapshotWorker().run(),
    )


def start_worker():
    def runner():
        asyncio.run(_run_workers())

    t = threading.Thread(target=runner, name="eth-market-data-workers", daemon=True)
    t.start()
    return t

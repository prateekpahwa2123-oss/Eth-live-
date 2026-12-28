"""Background persistence and outcome evaluation for controller signals."""
import asyncio
import logging
from datetime import datetime, timezone

from .config import DB_PATH
from .store import Store
from .market_store import MarketStore
from .intelligence import build_intelligence

log = logging.getLogger("eth-snapshot-worker")


class ControllerSnapshotWorker:
    def __init__(self):
        self.options_store = Store(DB_PATH)
        self.market_store = MarketStore(DB_PATH)

    async def run(self):
        while True:
            try:
                now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
                context = self.market_store.context(48)
                ticker = context.get("ticker") or {}
                observed = int(ticker.get("observed_at_ms") or 0)
                age = now_ms - observed
                reference_price = ticker.get("last_price") or ticker.get("mark_price") or ticker.get("index_price")
                if 0 <= age <= 90_000 and reference_price:
                    intelligence = build_intelligence(
                        self.options_store.get_instruments(),
                        self.options_store.get_recent_trades(100),
                        self.options_store.get_instrument_history(24),
                        context,
                    )
                    self.market_store.save_controller_snapshot(
                        now_ms, reference_price, intelligence["verdict"],
                        intelligence.get("directional_score"), intelligence.get("confidence"),
                        intelligence.get("independent_domains", 0),
                        intelligence.get("missing_critical_feeds", []),
                    )
                self.market_store.evaluate_controller_snapshots(now_ms)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Controller snapshot cycle failed")
            await asyncio.sleep(60)

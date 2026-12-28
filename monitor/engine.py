import asyncio
import json
import logging
import time
from datetime import datetime, timezone, timedelta

import websockets

from .config import (
    WS_URL,
    CURRENCY,
    MAX_EXPIRIES,
    STRIKE_BAND_PCT,
    REFRESH_SECONDS,
    MIN_TRADE_USD,
    OI_CHANGE_PCT,
    IV_CHANGE_POINTS,
)
from .store import Store

log = logging.getLogger("eth-monitor")


class DeribitMonitor:
    def __init__(self):
        self.store = Store()
        self.req_id = 10
        self.pending_requests = {}
        self.subscribed = set()
        self.instrument_meta = {}
        self.last_alert = {}

    async def rpc(self, ws, method, params=None):
        """Send a JSON-RPC request and remember what its response belongs to."""
        self.req_id += 1
        request_id = self.req_id
        self.pending_requests[request_id] = method
        request = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        }
        await ws.send(json.dumps(request))
        return request_id

    async def get_instruments(self, ws):
        return await self.rpc(
            ws,
            "public/get_instruments",
            {"currency": CURRENCY, "kind": "option", "expired": False},
        )

    @staticmethod
    def is_monthly_expiry(expiration_timestamp):
        """Deribit monthly ETH options expire on the last Friday of the month."""
        try:
            expiry = datetime.fromtimestamp(float(expiration_timestamp) / 1000, timezone.utc).date()
        except (TypeError, ValueError, OSError, OverflowError):
            return False
        if expiry.weekday() != 4:
            return False
        last_day = (expiry.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        while last_day.weekday() != 4:
            last_day -= timedelta(days=1)
        return expiry == last_day

    async def choose_instruments(self, instruments):
        # Include all strikes for nearest expiries plus the nearest monthly expiry,
        # even when daily/weekly expiries would otherwise push it outside the cap.
        valid = [
            item
            for item in instruments
            if isinstance(item, dict)
            and item.get("is_active")
            and item.get("instrument_name")
        ]
        expiries = sorted({
            item.get("expiration_timestamp")
            for item in valid
            if item.get("expiration_timestamp")
        })
        chosen_expiries = set(expiries[:MAX_EXPIRIES])
        monthly = [expiry for expiry in expiries if self.is_monthly_expiry(expiry)]
        if monthly:
            chosen_expiries.add(monthly[0])
        return [
            item for item in valid
            if item.get("expiration_timestamp") in chosen_expiries
        ]

    async def subscribe_instruments(self, ws, instruments):
        channels = []
        for inst in instruments:
            name = inst.get("instrument_name")
            if not name or name in self.subscribed:
                continue

            channels.extend(
                [f"ticker.{name}.100ms", f"trades.{name}.agg2"]
            )
            self.instrument_meta[name] = inst
            # Mark as subscribed only after the request is sent successfully.
            self.subscribed.add(name)

        # Keep request batches manageable.
        for i in range(0, len(channels), 100):
            await self.rpc(
                ws,
                "public/subscribe",
                {"channels": channels[i : i + 100]},
            )

    def maybe_alert(self, old, instrument, data):
        if not old:
            return

        old_oi = old.get("open_interest")
        old_iv = old.get("mark_iv")
        oi = data.get("open_interest")
        iv = data.get("mark_iv")
        now = time.time()

        if old_oi and oi and old_oi > 0:
            pct = (oi - old_oi) / old_oi * 100
            if (
                abs(pct) >= OI_CHANGE_PCT
                and now - self.last_alert.get((instrument, "oi"), 0) > 120
            ):
                self.store.add_alert(
                    "medium",
                    "OI CHANGE",
                    instrument,
                    f"Open interest changed {pct:+.1f}% "
                    f"({old_oi:,.2f} → {oi:,.2f}). "
                    "OI does not reveal whether positions were bought or written.",
                )
                self.last_alert[(instrument, "oi")] = now

        if old_iv is not None and iv is not None:
            delta = iv - old_iv
            if (
                abs(delta) >= IV_CHANGE_POINTS
                and now - self.last_alert.get((instrument, "iv"), 0) > 120
            ):
                self.store.add_alert(
                    "medium",
                    "IV MOVE",
                    instrument,
                    f"Mark IV moved {delta:+.2f} volatility points. "
                    "Check price, spread and surrounding strikes for confirmation.",
                )
                self.last_alert[(instrument, "iv")] = now

    async def handle_subscription(self, msg):
        params = msg.get("params", {})
        channel = params.get("channel", "")
        data = params.get("data", {})

        self.store.status(
            last_event_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            last_error="",
        )

        if channel.startswith("ticker."):
            name = (
                data.get("instrument_name")
                if isinstance(data, dict)
                else None
            ) or channel.split(".")[1]
            if isinstance(data, dict):
                old = self.store.upsert_instrument(name, data)
                self.maybe_alert(old, name, data)
            return

        if channel.startswith("trades."):
            trades = data if isinstance(data, list) else [data]
            for trade in trades:
                if not isinstance(trade, dict):
                    continue
                inserted, usd = self.store.save_trade(trade)
                if inserted and usd >= MIN_TRADE_USD:
                    direction = (trade.get("direction") or "unknown").upper()
                    self.store.add_alert(
                        "low",
                        "LARGE AGGRESSOR TRADE",
                        trade.get("instrument_name"),
                        f"{direction} aggressor trade approx ${usd:,.0f}; "
                        f"price {trade.get('price')}, amount {trade.get('amount')}. "
                        "Aggressor side is not proof of opening/closing.",
                    )

    async def handle_message(self, ws, msg):
        # Notifications are market-data updates, not RPC responses.
        if msg.get("method") == "subscription":
            await self.handle_subscription(msg)
            return

        # Match JSON-RPC responses to the request that generated them.
        response_id = msg.get("id")
        if response_id is not None:
            method = self.pending_requests.pop(response_id, None)

            if "error" in msg:
                log.warning("Deribit RPC error for %s: %s", method, msg["error"])
                self.store.status(last_error=str(msg["error"])[:500])
                return

            result = msg.get("result")
            if method == "public/get_instruments" and isinstance(result, list):
                chosen = await self.choose_instruments(result)
                await self.subscribe_instruments(ws, chosen)
                self.store.status(
                    last_instrument_refresh=datetime.now(timezone.utc).isoformat(
                        timespec="seconds"
                    ),
                    last_error="",
                )
            # Subscribe acknowledgements and other RPC results are intentionally
            # ignored; they must not be mistaken for instrument metadata.
            return

        # Ignore unrecognized message shapes without crashing the feed.
        log.debug("Ignoring unrecognized Deribit message: %s", msg)

    async def run(self):
        while True:
            try:
                self.store.status(connected=0, last_error="")

                # Each new connection needs fresh subscriptions. The old channel
                # names from a disconnected socket are not active on this socket.
                self.subscribed.clear()
                self.pending_requests.clear()

                async with websockets.connect(
                    WS_URL,
                    ping_interval=20,
                    ping_timeout=60,
                    close_timeout=5,
                    max_size=2**22,
                ) as ws:
                    self.store.status(connected=1, last_error="")
                    await self.get_instruments(ws)
                    last_refresh = time.time()

                    # Let the WebSocket library's ping/pong detect dead connections.
                    # Do not force a reconnect just because the market feed is quiet.
                    while True:
                        raw = await ws.recv()
                        msg = json.loads(raw)
                        if not isinstance(msg, dict):
                            continue

                        await self.handle_message(ws, msg)

                        if time.time() - last_refresh > REFRESH_SECONDS:
                            await self.get_instruments(ws)
                            last_refresh = time.time()

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("WebSocket loop failed")
                self.store.status(
                    connected=0,
                    last_error=str(exc)[:500],
                )
                await asyncio.sleep(5)


def run_worker():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(DeribitMonitor().run())

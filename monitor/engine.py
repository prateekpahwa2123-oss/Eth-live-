import asyncio, json, logging, time
from datetime import datetime, timezone
import websockets
from .config import WS_URL, CURRENCY, MAX_EXPIRIES, STRIKE_BAND_PCT, REFRESH_SECONDS, MIN_TRADE_USD, OI_CHANGE_PCT, IV_CHANGE_POINTS
from .store import Store

log = logging.getLogger("eth-monitor")

class DeribitMonitor:
    def __init__(self):
        self.store = Store()
        self.req_id = 10
        self.subscribed = set()
        self.instrument_meta = {}
        self.last_alert = {}

    async def rpc(self, ws, method, params=None):
        self.req_id += 1
        await ws.send(json.dumps({"jsonrpc":"2.0","id":self.req_id,"method":method,"params":params or {}}))

    async def get_instruments(self, ws):
        await self.rpc(ws, "public/get_instruments", {"currency":CURRENCY,"kind":"option","expired":False})

    async def choose_instruments(self, instruments):
        # Include all strikes for the nearest active expiries; no strike filter until spot is known.
        valid = [x for x in instruments if x.get("is_active") and x.get("instrument_name")]
        expiries = sorted({x.get("expiration_timestamp", 0) for x in valid if x.get("expiration_timestamp")})
        chosen_ts = set(expiries[:MAX_EXPIRIES])
        chosen = [x for x in valid if x.get("expiration_timestamp") in chosen_ts]
        return chosen

    async def subscribe_instruments(self, ws, instruments):
        channels = []
        for inst in instruments:
            name = inst["instrument_name"]
            if name in self.subscribed: continue
            self.subscribed.add(name)
            channels.extend([f"ticker.{name}.100ms", f"trades.{name}.agg2"])
            self.instrument_meta[name] = inst
        # Keep batches manageable.
        for i in range(0, len(channels), 100):
            await self.rpc(ws, "public/subscribe", {"channels":channels[i:i+100]})

    def maybe_alert(self, old, instrument, data):
        if not old: return
        old_oi, old_iv = old.get("open_interest"), old.get("mark_iv")
        oi, iv = data.get("open_interest"), data.get("mark_iv")
        now = time.time()
        if old_oi and oi and old_oi > 0:
            pct = (oi-old_oi)/old_oi*100
            if abs(pct) >= OI_CHANGE_PCT and now-self.last_alert.get((instrument,"oi"),0)>120:
                self.store.add_alert("medium","OI CHANGE",instrument,
                    f"Open interest changed {pct:+.1f}% ({old_oi:,.2f} → {oi:,.2f}). OI does not reveal whether positions were bought or written.")
                self.last_alert[(instrument,"oi")] = now
        if old_iv is not None and iv is not None:
            delta = iv-old_iv
            if abs(delta) >= IV_CHANGE_POINTS and now-self.last_alert.get((instrument,"iv"),0)>120:
                self.store.add_alert("medium","IV MOVE",instrument,
                    f"Mark IV moved {delta:+.2f} volatility points. Check price, spread and surrounding strikes for confirmation.")
                self.last_alert[(instrument,"iv")] = now

    async def handle(self, msg):
        if "result" in msg and isinstance(msg["result"], list):
            instruments = await self.choose_instruments(msg["result"])
            # Subscription is done by the caller after receiving the instrument list.
            return instruments
        if msg.get("method") != "subscription": return None
        p = msg.get("params", {})
        channel = p.get("channel", "")
        data = p.get("data", {})
        self.store.status(last_event_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), last_error="")
        if channel.startswith("ticker."):
            name = data.get("instrument_name") or channel.split(".")[1]
            old = self.store.upsert_instrument(name, data)
            self.maybe_alert(old, name, data)
            return None
        if channel.startswith("trades."):
            trades = data if isinstance(data, list) else [data]
            for t in trades:
                inserted, usd = self.store.save_trade(t)
                if inserted and usd >= MIN_TRADE_USD:
                    direction = (t.get("direction") or "unknown").upper()
                    typ = "TRADE PRINT"
                    self.store.add_alert("low","LARGE AGGRESSOR TRADE",t.get("instrument_name"),
                        f"{direction} aggressor trade approx ${usd:,.0f}; price {t.get('price')}, amount {t.get('amount')}. Aggressor side is not proof of opening/closing.")
            return None
        return None

    async def run(self):
        while True:
            try:
                self.store.status(connected=0, last_error="")
                async with websockets.connect(WS_URL, ping_interval=20, ping_timeout=20, close_timeout=5, max_size=2**22) as ws:
                    self.store.status(connected=1, last_error="")
                    await self.get_instruments(ws)
                    last_refresh = time.time()
                    while True:
                        raw = await asyncio.wait_for(ws.recv(), timeout=35)
                        msg = json.loads(raw)
                        if "result" in msg and isinstance(msg["result"], list):
                            chosen = await self.choose_instruments(msg["result"])
                            await self.subscribe_instruments(ws, chosen)
                            self.store.status(last_instrument_refresh=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                        else:
                            await self.handle(msg)
                        if time.time()-last_refresh > REFRESH_SECONDS:
                            await self.get_instruments(ws)
                            last_refresh = time.time()
            except Exception as e:
                log.exception("WebSocket loop failed")
                self.store.status(connected=0, last_error=str(e)[:500])
                await asyncio.sleep(5)

def run_worker():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(DeribitMonitor().run())

import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from .config import DB_PATH

def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

class Store:
    def __init__(self, path=DB_PATH):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.init()

    def connect(self):
        c = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def init(self):
        with self.connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS status (id INTEGER PRIMARY KEY CHECK(id=1), connected INTEGER,
              last_event_at TEXT, last_error TEXT, last_instrument_refresh TEXT);
            INSERT OR IGNORE INTO status(id,connected) VALUES(1,0);
            CREATE TABLE IF NOT EXISTS instruments (
              instrument TEXT PRIMARY KEY, expiry TEXT, strike REAL, option_type TEXT,
              mark_price REAL, mark_iv REAL, open_interest REAL, volume REAL,
              best_bid_price REAL, best_ask_price REAL, delta REAL, gamma REAL, underlying_price REAL, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS instrument_history (id INTEGER PRIMARY KEY AUTOINCREMENT, instrument TEXT NOT NULL, observed_at_ms INTEGER NOT NULL, open_interest REAL, mark_iv REAL, mark_price REAL, volume REAL, underlying_price REAL, UNIQUE(instrument, observed_at_ms));
            CREATE INDEX IF NOT EXISTS idx_history_instrument_time ON instrument_history(instrument, observed_at_ms);
            CREATE TABLE IF NOT EXISTS trades (
              trade_id TEXT PRIMARY KEY, instrument TEXT, direction TEXT, price REAL, amount REAL,
              usd_size REAL, trade_timestamp INTEGER, iv REAL, received_at TEXT);
            CREATE TABLE IF NOT EXISTS alerts (
              id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, severity TEXT, event_type TEXT,
              instrument TEXT, message TEXT);
            """)
            # Lightweight migration for an existing local database.
            cols = [r[1] for r in c.execute("PRAGMA table_info(instruments)").fetchall()]
            if "underlying_price" not in cols:
                c.execute("ALTER TABLE instruments ADD COLUMN underlying_price REAL")

    def status(self, **kwargs):
        allowed = {"connected", "last_event_at", "last_error", "last_instrument_refresh"}
        fields = {k:v for k,v in kwargs.items() if k in allowed}
        if not fields: return
        with self.connect() as c:
            c.execute("UPDATE status SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=1", list(fields.values()))

    def get_status(self):
        with self.connect() as c:
            r = c.execute("SELECT * FROM status WHERE id=1").fetchone()
            return dict(r) if r else {}

    def upsert_instrument(self, instrument, data):
        expiry, strike, opt = parse_instrument(instrument)
        greeks = data.get(" greeks") or data.get("greeks") or {}
        row = (instrument, expiry, strike, opt, data.get("mark_price"), data.get("mark_iv"),
               data.get("open_interest"), (data.get("stats") or {}).get("volume"),
               data.get("best_bid_price"), data.get("best_ask_price"),
               greeks.get("delta"), greeks.get("gamma"), data.get("underlying_price"), utcnow())
        with self.connect() as c:
            old = c.execute("SELECT open_interest,mark_iv,updated_at FROM instruments WHERE instrument=?", (instrument,)).fetchone()
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            should_record = old is None
            if old:
                old_oi, old_iv = old["open_interest"], old["mark_iv"]
                oi, iv = data.get("open_interest"), data.get("mark_iv")
                oi_changed = old_oi is not None and oi is not None and abs(float(oi)-float(old_oi)) > 0
                iv_changed = old_iv is not None and iv is not None and abs(float(iv)-float(old_iv)) >= 0.1
                try:
                    age = (datetime.now(timezone.utc)-datetime.fromisoformat(old["updated_at"])).total_seconds()
                except (TypeError, ValueError):
                    age = 999
                should_record = oi_changed or iv_changed or age >= 60
            if should_record:
                c.execute("INSERT OR IGNORE INTO instrument_history(instrument,observed_at_ms,open_interest,mark_iv,mark_price,volume,underlying_price) VALUES(?,?,?,?,?,?,?)", (instrument,now_ms,data.get("open_interest"),data.get("mark_iv"),data.get("mark_price"),(data.get("stats") or {}).get("volume"),data.get("underlying_price")))
            c.execute("""INSERT INTO instruments VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(instrument) DO UPDATE SET expiry=excluded.expiry,strike=excluded.strike,
              option_type=excluded.option_type,mark_price=excluded.mark_price,mark_iv=excluded.mark_iv,
              open_interest=excluded.open_interest,volume=excluded.volume,best_bid_price=excluded.best_bid_price,
              best_ask_price=excluded.best_ask_price,delta=excluded.delta,gamma=excluded.gamma,
              underlying_price=excluded.underlying_price,updated_at=excluded.updated_at""", row)
        return dict(old) if old else None

    def save_trade(self, t):
        tid = str(t.get("trade_id") or t.get("trade_seq") or f"{t.get('instrument_name')}-{t.get('timestamp')}-{t.get('price')}")
        amount = float(t.get("amount") or 0)
        price = float(t.get("price") or 0)
        index_price = float(t.get("index_price") or 0)
        # ETH option premium is quoted in ETH; convert estimated premium value to USD.
        usd_size = amount * price * index_price if index_price else 0.0
        with self.connect() as c:
            cur = c.execute("""INSERT OR IGNORE INTO trades VALUES(?,?,?,?,?,?,?,?,?)""",
              (tid, t.get("instrument_name"), t.get("direction"), price, amount, usd_size,
               t.get("timestamp"), t.get("iv"), utcnow()))
            return cur.rowcount == 1, usd_size

    def get_instrument_history(self, hours=24):
        cutoff = int((datetime.now(timezone.utc).timestamp()-hours*3600)*1000)
        with self.connect() as c:
            rows = c.execute("SELECT instrument,observed_at_ms,open_interest,mark_iv,mark_price,volume,underlying_price FROM instrument_history WHERE observed_at_ms>=? ORDER BY instrument,observed_at_ms", (cutoff,)).fetchall()
            return [dict(r) for r in rows]

    def add_alert(self, severity, event_type, instrument, message):
        with self.connect() as c:
            c.execute("INSERT INTO alerts(created_at,severity,event_type,instrument,message) VALUES(?,?,?,?,?)",
                      (utcnow(), severity, event_type, instrument, message))

    def get_alerts(self, limit=40):
        with self.connect() as c:
            return [dict(x) for x in c.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))]

    def get_instruments(self):
        with self.connect() as c:
            return [dict(x) for x in c.execute("SELECT * FROM instruments ORDER BY expiry,strike")]

    def get_summary(self):
        with self.connect() as c:
            rows = c.execute("SELECT * FROM instruments").fetchall()
            trades = c.execute("SELECT direction, SUM(usd_size) s FROM trades WHERE julianday(received_at) >= julianday('now','-10 minutes') GROUP BY direction").fetchall()
        under_values = [float(r["underlying_price"]) for r in rows if r["underlying_price"]]
        under = under_values[-1] if under_values else None
        call = put = 0.0
        for r in rows:
            if r["option_type"] == "C": call += float(r["volume"] or 0)
            if r["option_type"] == "P": put += float(r["volume"] or 0)
        buy = sell = 0.0
        for r in trades:
            if (r["direction"] or "").lower() == "buy": buy += r["s"] or 0
            elif (r["direction"] or "").lower() == "sell": sell += r["s"] or 0
        # A cautious tape-bias heuristic, not a directional forecast.
        if buy + sell < 1:
            bias, reason = "WAITING FOR TRADE FLOW", "No recent classified trade flow is available."
        elif buy > sell * 1.15:
            bias, reason = "BUY-AGGRESSOR FLOW", f"Recent buy-aggressor notional exceeds sell-aggressor notional ({buy:,.0f} vs {sell:,.0f} USD)."
        elif sell > buy * 1.15:
            bias, reason = "SELL-AGGRESSOR FLOW", f"Recent sell-aggressor notional exceeds buy-aggressor notional ({sell:,.0f} vs {buy:,.0f} USD)."
        else:
            bias, reason = "MIXED FLOW", "Buy and sell aggressor notional are relatively balanced."
        # Underlying price is refreshed from ticker underlying_price and stored in meta status in later versions.
        return {"tracked_count": len(rows), "underlying_price": under, "bias": bias, "bias_reason": reason}


    def get_recent_trades(self, limit=100):
        with self.connect() as c:
            rows = c.execute(
                "SELECT * FROM trades ORDER BY trade_timestamp DESC LIMIT ?",
                (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_trade_activity(self, minutes=60):
        with self.connect() as c:
            rows = c.execute("""
                SELECT instrument,
                       COUNT(*) AS trade_count,
                       SUM(CASE WHEN lower(direction)='buy' THEN 1 ELSE 0 END) AS buy_count,
                       SUM(CASE WHEN lower(direction)='sell' THEN 1 ELSE 0 END) AS sell_count,
                       SUM(CASE WHEN lower(direction)='buy' THEN amount*price ELSE 0 END) AS buy_premium_eth,
                       SUM(CASE WHEN lower(direction)='sell' THEN amount*price ELSE 0 END) AS sell_premium_eth,
                       SUM(CASE WHEN lower(direction)='buy' THEN usd_size ELSE 0 END) AS buy_usd,
                       SUM(CASE WHEN lower(direction)='sell' THEN usd_size ELSE 0 END) AS sell_usd
                FROM trades
                WHERE julianday(received_at) >= julianday('now', ?)
                GROUP BY instrument
                ORDER BY (buy_usd + sell_usd) DESC
            """, (f"-{int(minutes)} minutes",)).fetchall()
            return [dict(r) for r in rows]

def parse_instrument(name):
    # Deribit option format: ETH-27DEC26-2000-C
    try:
        parts = name.split("-")
        expiry = parts[1]
        strike = float(parts[2])
        opt = parts[3]
        return expiry, strike, opt
    except Exception:
        return "", None, ""

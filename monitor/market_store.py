"""Persistent storage for independent ETH perpetual, order-book and candle feeds."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from .config import DB_PATH


class MarketStore:
    def __init__(self, path=DB_PATH):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS market_snapshots (
              id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at_ms INTEGER NOT NULL,
              instrument TEXT NOT NULL, mark_price REAL, index_price REAL,
              open_interest REAL, funding_8h REAL, best_bid REAL, best_ask REAL,
              UNIQUE(instrument, observed_at_ms));
            CREATE INDEX IF NOT EXISTS idx_market_snapshots_time ON market_snapshots(instrument, observed_at_ms);
            CREATE TABLE IF NOT EXISTS orderbook_snapshots (
              id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at_ms INTEGER NOT NULL,
              instrument TEXT NOT NULL, bid_depth_usd REAL, ask_depth_usd REAL,
              imbalance REAL, spread_bps REAL);
            CREATE INDEX IF NOT EXISTS idx_book_time ON orderbook_snapshots(instrument, observed_at_ms);
            CREATE TABLE IF NOT EXISTS eth_candles (
              instrument TEXT NOT NULL, resolution TEXT NOT NULL, tick_ms INTEGER NOT NULL,
              open REAL, high REAL, low REAL, close REAL, volume REAL,
              PRIMARY KEY(instrument, resolution, tick_ms));
            CREATE INDEX IF NOT EXISTS idx_candles_time ON eth_candles(instrument, resolution, tick_ms);
            CREATE TABLE IF NOT EXISTS market_feed_status (
              feed TEXT PRIMARY KEY, last_success_ms INTEGER, last_error TEXT);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def save_ticker(self, instrument, data):
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        with self.connect() as db:
            db.execute("""INSERT OR REPLACE INTO market_snapshots
              (observed_at_ms,instrument,mark_price,index_price,open_interest,funding_8h,best_bid,best_ask)
              VALUES(?,?,?,?,?,?,?,?)""",
              (now, instrument, data.get("mark_price"), data.get("index_price"),
               data.get("open_interest"), data.get("funding_8h"), data.get("best_bid_price"),
               data.get("best_ask_price")))

    def save_orderbook(self, instrument, data):
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        bids, asks = data.get("bids") or [], data.get("asks") or []
        bid_usd = sum(float(x[1]) * float(x[0]) for x in bids if len(x) >= 2)
        ask_usd = sum(float(x[1]) * float(x[0]) for x in asks if len(x) >= 2)
        total = bid_usd + ask_usd
        imbalance = (bid_usd - ask_usd) / total if total else None
        bid, ask = data.get("best_bid_price"), data.get("best_ask_price")
        mid = (float(bid) + float(ask)) / 2 if bid and ask else 0
        spread = ((float(ask) - float(bid)) / mid * 10000) if mid else None
        with self.connect() as db:
            db.execute("""INSERT INTO orderbook_snapshots
              (observed_at_ms,instrument,bid_depth_usd,ask_depth_usd,imbalance,spread_bps)
              VALUES(?,?,?,?,?,?)""", (now, instrument, bid_usd, ask_usd, imbalance, spread))

    def save_candles(self, instrument, resolution, result):
        ticks = result.get("ticks") or []
        fields = [result.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
        rows = []
        for i, tick in enumerate(ticks):
            vals = [arr[i] if i < len(arr) else None for arr in fields]
            rows.append((instrument, str(resolution), int(tick), *vals))
        if rows:
            with self.connect() as db:
                db.executemany("""INSERT OR REPLACE INTO eth_candles
                  (instrument,resolution,tick_ms,open,high,low,close,volume)
                  VALUES(?,?,?,?,?,?,?,?)""", rows)

    def set_feed_status(self, feed, error=None):
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        with self.connect() as db:
            db.execute("""INSERT INTO market_feed_status(feed,last_success_ms,last_error)
              VALUES(?,?,?) ON CONFLICT(feed) DO UPDATE SET
              last_success_ms=excluded.last_success_ms,last_error=excluded.last_error""",
              (feed, now if error is None else None, str(error)[:400] if error else None))

    def context(self, hours=48):
        cutoff = int((datetime.now(timezone.utc).timestamp() - hours * 3600) * 1000)
        with self.connect() as db:
            ticker = db.execute("""SELECT * FROM market_snapshots
              WHERE instrument='ETH-PERPETUAL' ORDER BY observed_at_ms DESC LIMIT 1""").fetchone()
            snapshots = db.execute("""SELECT * FROM market_snapshots
              WHERE instrument='ETH-PERPETUAL' AND observed_at_ms>=?
              ORDER BY observed_at_ms""", (cutoff,)).fetchall()
            book = db.execute("""SELECT * FROM orderbook_snapshots
              WHERE instrument='ETH-PERPETUAL' ORDER BY observed_at_ms DESC LIMIT 1""").fetchone()
            candles = db.execute("""SELECT * FROM eth_candles
              WHERE instrument='ETH-PERPETUAL' AND resolution='1'
              AND tick_ms>=? ORDER BY tick_ms""", (cutoff,)).fetchall()
            status = db.execute("SELECT * FROM market_feed_status").fetchall()
        return {"ticker": dict(ticker) if ticker else None,
                "snapshots": [dict(x) for x in snapshots],
                "orderbook": dict(book) if book else None,
                "candles": [dict(x) for x in candles],
                "feed_status": [dict(x) for x in status]}

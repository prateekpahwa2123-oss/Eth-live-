"""Persistent storage for independent ETH perpetual, order-book and candle feeds."""
import sqlite3
import json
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
              imbalance REAL, spread_bps REAL, levels_json TEXT);
            CREATE INDEX IF NOT EXISTS idx_book_time ON orderbook_snapshots(instrument, observed_at_ms);
            CREATE TABLE IF NOT EXISTS eth_candles (
              instrument TEXT NOT NULL, resolution TEXT NOT NULL, tick_ms INTEGER NOT NULL,
              open REAL, high REAL, low REAL, close REAL, volume REAL,
              PRIMARY KEY(instrument, resolution, tick_ms));
            CREATE INDEX IF NOT EXISTS idx_candles_time ON eth_candles(instrument, resolution, tick_ms);
            CREATE TABLE IF NOT EXISTS spot_trades (
              agg_id INTEGER PRIMARY KEY, trade_time_ms INTEGER NOT NULL,
              price REAL NOT NULL, quantity REAL NOT NULL, quote_quantity REAL NOT NULL,
              buyer_is_maker INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_spot_trades_time ON spot_trades(trade_time_ms);
            CREATE TABLE IF NOT EXISTS futures_trades (
              agg_id INTEGER PRIMARY KEY, trade_time_ms INTEGER NOT NULL,
              price REAL NOT NULL, quantity REAL NOT NULL, quote_quantity REAL NOT NULL,
              buyer_is_maker INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_futures_trades_time ON futures_trades(trade_time_ms);
            CREATE TABLE IF NOT EXISTS market_feed_status (
              feed TEXT PRIMARY KEY, last_success_ms INTEGER, last_error TEXT);
            CREATE TABLE IF NOT EXISTS liquidation_events (
              order_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, side TEXT NOT NULL,
              event_time_ms INTEGER NOT NULL, price REAL NOT NULL,
              quantity REAL NOT NULL, notional_usd REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_liquidations_time
              ON liquidation_events(symbol, event_time_ms);
            CREATE TABLE IF NOT EXISTS controller_snapshots (
              bucket_ms INTEGER PRIMARY KEY, observed_at_ms INTEGER NOT NULL,
              spot_price REAL NOT NULL, verdict TEXT NOT NULL,
              directional_score REAL, confidence TEXT,
              independent_domains INTEGER NOT NULL, missing_feeds TEXT,
              return_4h REAL, hit_4h INTEGER, evaluated_4h_ms INTEGER,
              return_12h REAL, hit_12h INTEGER, evaluated_12h_ms INTEGER,
              return_24h REAL, hit_24h INTEGER, evaluated_24h_ms INTEGER);
            CREATE TABLE IF NOT EXISTS intelligence_signal_state (
              signal_type TEXT PRIMARY KEY, signature TEXT NOT NULL,
              state TEXT NOT NULL, updated_at_ms INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS intelligence_signal_history (
              id INTEGER PRIMARY KEY AUTOINCREMENT, signal_type TEXT NOT NULL,
              state TEXT NOT NULL, severity TEXT NOT NULL,
              message TEXT NOT NULL, created_at_ms INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_intelligence_signal_history
              ON intelligence_signal_history(created_at_ms DESC);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(orderbook_snapshots)").fetchall()}
            if "levels_json" not in columns:
                db.execute("ALTER TABLE orderbook_snapshots ADD COLUMN levels_json TEXT")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db


    def record_intelligence_signals(self, leading_signal, profit_booking, now_ms=None):
        """Persist signal state transitions; identical refreshes do not create duplicates."""
        now = int(now_ms or datetime.now(timezone.utc).timestamp() * 1000)
        leading = leading_signal or {}
        profit = profit_booking or {}
        candidates = [
            {
                "signal_type": "EARLY_BREAKOUT",
                "signature": "|".join(str(leading.get(key) or "") for key in
                                       ("stage", "bias", "early_warning")),
                "state": str(leading.get("stage") or "UNAVAILABLE"),
                "severity": ("WARNING" if leading.get("stage") in
                             ("FAILED_BREAKOUT", "BREAKOUT_ATTEMPT") else
                             "INFO" if leading.get("stage") in
                             ("BUILDING", "WATCH", "CONFIRMED_OR_EXTENDED") else "NEUTRAL"),
                "message": (f'{leading.get("stage", "UNAVAILABLE")} · '
                            f'{leading.get("bias", "NEUTRAL")} · '
                            f'{leading.get("invalidation", "No invalidation level available.")}'),
            },
            {
                "signal_type": "PROFIT_PROTECTION",
                "signature": "|".join(str(profit.get(key) or "") for key in
                                       ("status", "move_direction", "book_percent", "weakness_score")),
                "state": str(profit.get("status") or "UNAVAILABLE"),
                "severity": ("WARNING" if int(profit.get("book_percent") or 0) >= 30 else
                             "INFO" if int(profit.get("book_percent") or 0) > 0 else "NEUTRAL"),
                "message": (f'{profit.get("status", "UNAVAILABLE")} · '
                            f'{profit.get("move_direction", "UNKNOWN")} · '
                            f'Suggested trim {int(profit.get("book_percent") or 0)}% · '
                            f'{profit.get("note", "")}'),
            },
        ]
        inserted = 0
        with self.connect() as db:
            for item in candidates:
                previous = db.execute(
                    "SELECT signature FROM intelligence_signal_state WHERE signal_type=?",
                    (item["signal_type"],),
                ).fetchone()
                if previous and previous["signature"] == item["signature"]:
                    continue
                db.execute("""INSERT INTO intelligence_signal_history
                    (signal_type,state,severity,message,created_at_ms)
                    VALUES(?,?,?,?,?)""",
                    (item["signal_type"], item["state"], item["severity"],
                     item["message"], now))
                db.execute("""INSERT INTO intelligence_signal_state
                    (signal_type,signature,state,updated_at_ms) VALUES(?,?,?,?)
                    ON CONFLICT(signal_type) DO UPDATE SET
                    signature=excluded.signature,state=excluded.state,
                    updated_at_ms=excluded.updated_at_ms""",
                    (item["signal_type"], item["signature"], item["state"], now))
                inserted += 1
        return inserted

    def get_intelligence_signal_history(self, limit=30):
        with self.connect() as db:
            rows = db.execute("""SELECT signal_type,state,severity,message,created_at_ms
                FROM intelligence_signal_history ORDER BY created_at_ms DESC,id DESC LIMIT ?""",
                (int(limit),)).fetchall()
        return [dict(row) for row in rows]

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
              (observed_at_ms,instrument,bid_depth_usd,ask_depth_usd,imbalance,spread_bps,levels_json)
              VALUES(?,?,?,?,?,?,?)""",
              (now, instrument, bid_usd, ask_usd, imbalance, spread,
               json.dumps({"bids": bids, "asks": asks})))

    def save_controller_snapshot(self, observed_at_ms, spot_price, verdict,
                                 directional_score=None, confidence="LOW",
                                 independent_domains=0, missing_feeds=None):
        try:
            price = float(spot_price)
            observed = int(observed_at_ms)
        except (TypeError, ValueError):
            return False
        if price <= 0 or observed <= 0:
            return False
        bucket = observed - observed % 300_000
        with self.connect() as db:
            existing = db.execute(
                "SELECT observed_at_ms FROM controller_snapshots WHERE bucket_ms=?",
                (bucket,),
            ).fetchone()
            if existing and observed - int(existing["observed_at_ms"]) < 60_000:
                return False
            db.execute("""INSERT INTO controller_snapshots
              (bucket_ms,observed_at_ms,spot_price,verdict,directional_score,
               confidence,independent_domains,missing_feeds)
              VALUES(?,?,?,?,?,?,?,?)
              ON CONFLICT(bucket_ms) DO UPDATE SET
              observed_at_ms=excluded.observed_at_ms,spot_price=excluded.spot_price,
              verdict=excluded.verdict,directional_score=excluded.directional_score,
              confidence=excluded.confidence,independent_domains=excluded.independent_domains,
              missing_feeds=excluded.missing_feeds""",
              (bucket, observed, price, str(verdict), directional_score,
               str(confidence), int(independent_domains),
               json.dumps(missing_feeds or [])))
        return True

    def evaluate_controller_snapshots(self, now_ms=None):
        now = int(now_ms or datetime.now(timezone.utc).timestamp() * 1000)
        evaluated = 0
        horizons = (("4h", 4), ("12h", 12), ("24h", 24))
        with self.connect() as db:
            latest = db.execute("""SELECT MAX(tick_ms) AS latest_tick FROM eth_candles
              WHERE instrument='ETH-PERPETUAL' AND resolution='1'""").fetchone()["latest_tick"]
            if latest is None:
                return 0
            rows = db.execute("SELECT * FROM controller_snapshots WHERE spot_price>0").fetchall()
            for row in rows:
                for label, hours in horizons:
                    if row[f"return_{label}"] is not None:
                        continue
                    target = int(row["observed_at_ms"]) + hours * 60 * 60 * 1000
                    # Evaluate only after the horizon has elapsed and the feed has
                    # progressed beyond it. Never substitute a much later candle
                    # for the intended 4h/12h/24h checkpoint.
                    if now < target + 60_000 or int(latest) < target + 60_000:
                        continue
                    future = db.execute("""SELECT close FROM eth_candles
                      WHERE instrument='ETH-PERPETUAL' AND resolution='1'
                      AND tick_ms>=? AND tick_ms<=? AND tick_ms + 60_000<=?
                      AND close IS NOT NULL ORDER BY tick_ms LIMIT 1""",
                      (target, target + 120_000, now)).fetchone()
                    if not future or not future["close"]:
                        continue
                    change = (float(future["close"]) / float(row["spot_price"]) - 1) * 100
                    verdict = (row["verdict"] or "").upper()
                    hit = None
                    if verdict in ("BULLISH", "BEARISH"):
                        hit = int((verdict == "BULLISH" and change > 0) or
                                  (verdict == "BEARISH" and change < 0))
                    db.execute(f"""UPDATE controller_snapshots SET
                      return_{label}=?,hit_{label}=?,evaluated_{label}_ms=?
                      WHERE bucket_ms=?""", (change, hit, now, row["bucket_ms"]))
                    evaluated += 1
        return evaluated

    def forecast_validation(self):
        result = {}
        with self.connect() as db:
            for label in ("4h", "12h", "24h"):
                row = db.execute(f"""SELECT COUNT(return_{label}) AS evaluated,
                  COUNT(hit_{label}) AS directional,
                  AVG(hit_{label}) AS hit_rate
                  FROM controller_snapshots WHERE return_{label} IS NOT NULL""").fetchone()
                result[label] = {
                    "evaluated": int(row["evaluated"] or 0),
                    "directional_signals": int(row["directional"] or 0),
                    "hit_rate": float(row["hit_rate"]) if row["hit_rate"] is not None else None,
                }
        return result

    def latest_candle_tick(self, instrument, resolution="1"):
        with self.connect() as db:
            row = db.execute("""SELECT MAX(tick_ms) AS latest_tick
              FROM eth_candles WHERE instrument=? AND resolution=?""",
              (instrument, str(resolution))).fetchone()
            return row["latest_tick"] if row else None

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


    def save_liquidation_event(self, message):
        order = message.get("o") or {}
        symbol = (order.get("s") or "").upper()
        side = (order.get("S") or "").upper()
        try:
            quantity = float(order.get("z") or 0)
            if quantity <= 0:
                quantity = float(order.get("q") or 0)
            price = float(order.get("ap") or 0) or float(order.get("p") or 0)
            event_time = int(order.get("T") or message.get("E") or datetime.now(timezone.utc).timestamp() * 1000)
        except (TypeError, ValueError):
            return False
        if symbol != "ETHUSDT" or side not in ("BUY", "SELL") or quantity <= 0 or price <= 0:
            return False
        order_id = str(order.get("i") or f"{symbol}-{event_time}-{side}-{price}-{quantity}")
        notional = price * quantity
        with self.connect() as db:
            db.execute("""INSERT INTO liquidation_events
              (order_id,symbol,side,event_time_ms,price,quantity,notional_usd)
              VALUES(?,?,?,?,?,?,?)
              ON CONFLICT(order_id) DO UPDATE SET
              event_time_ms=excluded.event_time_ms,price=excluded.price,
              quantity=excluded.quantity,notional_usd=excluded.notional_usd""",
              (order_id, symbol, side, event_time, price, quantity, notional))
        return True

    def latest_spot_agg_id(self):
        with self.connect() as db:
            row = db.execute("SELECT MAX(agg_id) AS latest_id FROM spot_trades").fetchone()
            return row["latest_id"] if row else None

    def save_spot_trades(self, trades):
        rows = []
        for trade in trades or []:
            try:
                rows.append((int(trade["a"]), int(trade["T"]), float(trade["p"]),
                             float(trade["q"]), float(trade.get("quoteQty") or float(trade["p"]) * float(trade["q"])),
                             1 if trade.get("m") else 0))
            except (KeyError, TypeError, ValueError):
                continue
        if rows:
            with self.connect() as db:
                db.executemany("""INSERT OR IGNORE INTO spot_trades
                  (agg_id,trade_time_ms,price,quantity,quote_quantity,buyer_is_maker)
                  VALUES(?,?,?,?,?,?)""", rows)

    def latest_futures_agg_id(self):
        with self.connect() as db:
            row = db.execute("SELECT MAX(agg_id) AS latest_id FROM futures_trades").fetchone()
            return row["latest_id"] if row else None

    def save_futures_trades(self, trades):
        """Persist Binance USD-M ETHUSDT aggregate trades by exchange trade ID."""
        rows = []
        for trade in trades or []:
            try:
                price = float(trade["p"])
                quantity = float(trade["q"])
                rows.append((int(trade["a"]), int(trade["T"]), price, quantity,
                             price * quantity, 1 if trade.get("m") else 0))
            except (KeyError, TypeError, ValueError):
                continue
        if rows:
            with self.connect() as db:
                db.executemany("""INSERT OR IGNORE INTO futures_trades
                  (agg_id,trade_time_ms,price,quantity,quote_quantity,buyer_is_maker)
                  VALUES(?,?,?,?,?,?)""", rows)

    def set_feed_status(self, feed, error=None):
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        with self.connect() as db:
            db.execute("""INSERT INTO market_feed_status(feed,last_success_ms,last_error)
              VALUES(?,?,?) ON CONFLICT(feed) DO UPDATE SET
              last_success_ms=COALESCE(excluded.last_success_ms,market_feed_status.last_success_ms),
              last_error=excluded.last_error""",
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
            btc_candles = db.execute("""SELECT * FROM eth_candles
              WHERE instrument='BTC-PERPETUAL' AND resolution='1'
              AND tick_ms>=? ORDER BY tick_ms""", (cutoff,)).fetchall()
            status = db.execute("SELECT * FROM market_feed_status").fetchall()
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            spot_rows = db.execute("""SELECT
              SUM(CASE WHEN buyer_is_maker=0 THEN quote_quantity ELSE 0 END) AS buy_usd,
              SUM(CASE WHEN buyer_is_maker=1 THEN quote_quantity ELSE 0 END) AS sell_usd,
              COUNT(*) AS trade_count, MAX(trade_time_ms) AS last_trade_ms
              FROM spot_trades WHERE trade_time_ms>=?""", (now_ms-3600000,)).fetchone()
            futures_rows = db.execute("""SELECT
              SUM(CASE WHEN buyer_is_maker=0 THEN quote_quantity ELSE 0 END) AS buy_usd,
              SUM(CASE WHEN buyer_is_maker=1 THEN quote_quantity ELSE 0 END) AS sell_usd,
              COUNT(*) AS trade_count, MAX(trade_time_ms) AS last_trade_ms
              FROM futures_trades WHERE trade_time_ms>=?""", (now_ms-3600000,)).fetchone()

            def flow_window(table, window_ms):
                row = db.execute(f"""SELECT
                  SUM(CASE WHEN buyer_is_maker=0 THEN quote_quantity ELSE 0 END) AS buy_usd,
                  SUM(CASE WHEN buyer_is_maker=1 THEN quote_quantity ELSE 0 END) AS sell_usd,
                  COUNT(*) AS trade_count, MAX(trade_time_ms) AS last_trade_ms
                  FROM {table} WHERE trade_time_ms>=?""", (now_ms-window_ms,)).fetchone()
                data = dict(row) if row else {}
                data["buy_usd"] = float(data.get("buy_usd") or 0)
                data["sell_usd"] = float(data.get("sell_usd") or 0)
                data["net_usd"] = data["buy_usd"] - data["sell_usd"]
                data["trade_count"] = int(data.get("trade_count") or 0)
                return data

            spot_futures_alignment = {}
            for label, window_ms in (("5m", 300000), ("15m", 900000), ("60m", 3600000)):
                spot_window = flow_window("spot_trades", window_ms)
                futures_window = flow_window("futures_trades", window_ms)
                both_fresh = bool(spot_window.get("last_trade_ms") and futures_window.get("last_trade_ms")
                    and now_ms-int(spot_window["last_trade_ms"]) <= 120000
                    and now_ms-int(futures_window["last_trade_ms"]) <= 120000)
                spot_net, futures_net = spot_window["net_usd"], futures_window["net_usd"]
                if not both_fresh:
                    alignment = "INSUFFICIENT_FRESH_DATA"
                elif spot_net > 0 and futures_net > 0:
                    alignment = "ALIGNED_BUYING"
                elif spot_net < 0 and futures_net < 0:
                    alignment = "ALIGNED_SELLING"
                elif spot_net * futures_net < 0:
                    alignment = "DIVERGENCE"
                else:
                    alignment = "MIXED_OR_NEUTRAL"
                spot_futures_alignment[label] = {
                    "spot": spot_window, "futures": futures_window,
                    "alignment": alignment, "both_fresh": both_fresh,
                }
            liquidation_rows = db.execute("""SELECT
              SUM(CASE WHEN side='BUY' THEN notional_usd ELSE 0 END) AS buy_usd,
              SUM(CASE WHEN side='SELL' THEN notional_usd ELSE 0 END) AS sell_usd,
              COUNT(*) AS event_count, MAX(event_time_ms) AS last_event_ms
              FROM liquidation_events WHERE symbol='ETHUSDT' AND event_time_ms>=?""",
              (int(datetime.now(timezone.utc).timestamp()*1000)-3600000,)).fetchone()
            liquidation_bins = db.execute("""SELECT
              CAST(price / 10 AS INTEGER) * 10 AS price_bucket,
              SUM(CASE WHEN side='BUY' THEN notional_usd ELSE 0 END) AS buy_usd,
              SUM(CASE WHEN side='SELL' THEN notional_usd ELSE 0 END) AS sell_usd,
              COUNT(*) AS event_count
              FROM liquidation_events WHERE symbol='ETHUSDT' AND event_time_ms>=?
              GROUP BY price_bucket ORDER BY (buy_usd + sell_usd) DESC LIMIT 20""",
              (int(datetime.now(timezone.utc).timestamp()*1000)-3600000,)).fetchall()
        return {"ticker": dict(ticker) if ticker else None,
                "snapshots": [dict(x) for x in snapshots],
                "orderbook": dict(book) if book else None,
                "candles": [dict(x) for x in candles],
                "btc_candles": [dict(x) for x in btc_candles],
                "feed_status": [dict(x) for x in status],
                "spot_flow": dict(spot_rows) if spot_rows else None,
                "futures_flow": dict(futures_rows) if futures_rows else None,
                "spot_futures_alignment": spot_futures_alignment,
                "liquidations": dict(liquidation_rows) if liquidation_rows else None,
                "liquidation_bins": [dict(x) for x in liquidation_bins],
                "forecast_validation": self.forecast_validation()}

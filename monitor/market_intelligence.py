"""Independent market-feed specialists for ETH technical, liquidity and leverage evidence."""
from datetime import datetime, timezone
import json
from statistics import median


def _report(agent, status, bias="UNAVAILABLE", score=0.0, evidence=None, limitations=None):
    return {"agent": agent, "status": status, "bias": bias,
            "score": round(max(-1.0, min(1.0, score)), 3),
            "evidence": evidence or [], "limitations": limitations or []}


def _fresh(timestamp_ms, max_age_seconds):
    if not timestamp_ms:
        return False
    age = datetime.now(timezone.utc).timestamp() - float(timestamp_ms) / 1000
    return 0 <= age <= max_age_seconds


def _ema(values, period):
    if len(values) < period:
        return None
    alpha = 2 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = alpha * value + (1 - alpha) * result
    return result


def _rsi(values, period=14):
    """Wilder-smoothed RSI, seeded with the first period of price changes."""
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = ((avg_gain * (period - 1)) + gain) / period
        avg_loss = ((avg_loss * (period - 1)) + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain else 50.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def _aggregate_candles(candles, minutes):
    """Aggregate only complete, consecutive UTC buckets of 1m candles."""
    buckets = {}
    width = minutes * 60_000
    for candle in candles:
        tick = int(candle.get("tick_ms") or 0)
        if tick <= 0:
            continue
        bucket = tick - tick % width
        buckets.setdefault(bucket, []).append(candle)

    aggregated = []
    for bucket in sorted(buckets):
        rows = sorted(buckets[bucket], key=lambda row: int(row.get("tick_ms") or 0))
        expected = [bucket + offset * 60_000 for offset in range(minutes)]
        actual = [int(row.get("tick_ms") or 0) for row in rows]
        if actual != expected:
            continue
        highs = [float(row["high"]) for row in rows if row.get("high") is not None]
        lows = [float(row["low"]) for row in rows if row.get("low") is not None]
        closes = [row.get("close") for row in rows if row.get("close") is not None]
        if len(closes) != minutes:
            continue
        aggregated.append({
            "tick_ms": bucket,
            "open": rows[0].get("open"),
            "high": max(highs) if highs else None,
            "low": min(lows) if lows else None,
            "close": closes[-1],
            "volume": sum(float(row.get("volume") or 0) for row in rows),
        })
    return aggregated


def _has_contiguous_bars(candles, minutes, required=60):
    """Require the indicator window to represent consecutive completed bars."""
    window = candles[-required:]
    if len(window) < required:
        return False
    stamps = [int(row.get("tick_ms") or 0) for row in window]
    step = minutes * 60_000
    return all(stamps[index] - stamps[index - 1] == step
               for index in range(1, len(stamps)))


def _cluster_pivot_levels(levels, tolerance=0.0015):
    clusters = []
    for value in sorted(levels):
        if not clusters:
            clusters.append([value])
            continue
        center = sum(clusters[-1]) / len(clusters[-1])
        if center and abs(value - center) / center <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [sum(group) / len(group) for group in clusters]


def _swing_levels(candles, spot, window=2):
    highs, lows = [], []
    for index in range(window, len(candles) - window):
        current = candles[index]
        if current.get("high") is None or current.get("low") is None:
            continue
        high = float(current["high"])
        low = float(current["low"])
        left = candles[index - window:index]
        right = candles[index + 1:index + window + 1]
        left_highs = [float(x["high"]) for x in left if x.get("high") is not None]
        right_highs = [float(x["high"]) for x in right if x.get("high") is not None]
        left_lows = [float(x["low"]) for x in left if x.get("low") is not None]
        right_lows = [float(x["low"]) for x in right if x.get("low") is not None]
        if left_highs and right_highs and high > max(left_highs) and high >= max(right_highs):
            highs.append(high)
        if left_lows and right_lows and low < min(left_lows) and low <= min(right_lows):
            lows.append(low)
    support = [x for x in _cluster_pivot_levels(lows) if x < spot]
    resistance = [x for x in _cluster_pivot_levels(highs) if x > spot]
    return sorted(support, reverse=True)[:3], sorted(resistance)[:3]


def technical_snapshot(context):
    """Return transparent multi-timeframe metrics from the stored 1m feed."""
    raw = context.get("candles") or []
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    # Deribit candle ticks identify the interval start. Exclude the still-forming
    # one-minute candle so indicators never treat an interim close as confirmed.
    candles = sorted(
        [x for x in raw if x.get("close") is not None
         and int(x.get("tick_ms") or 0) + 60_000 <= now_ms],
        key=lambda x: int(x.get("tick_ms") or 0),
    )
    result = {"timeframes": [], "vwap_24h": None, "latest_close": None,
              "candle_count_1m": len(candles), "fresh": False}
    if not candles:
        return result
    result["latest_close"] = float(candles[-1]["close"])
    result["fresh"] = _fresh(candles[-1].get("tick_ms"), 180)
    recent = [x for x in candles if int(x.get("tick_ms") or 0) >= now_ms - 24 * 60 * 60 * 1000]
    vwap_num = 0.0
    vwap_den = 0.0
    for candle in recent:
        volume = float(candle.get("volume") or 0)
        high, low, close = candle.get("high"), candle.get("low"), candle.get("close")
        if volume > 0 and high is not None and low is not None and close is not None:
            typical = (float(high) + float(low) + float(close)) / 3
            vwap_num += typical * volume
            vwap_den += volume
    if vwap_den:
        result["vwap_24h"] = vwap_num / vwap_den

    frame_15m = _aggregate_candles(candles, 15)
    recent_15m = [
        x for x in frame_15m
        if int(x.get("tick_ms") or 0) >= now_ms - 24 * 60 * 60 * 1000
        and int(x.get("tick_ms") or 0) + 15 * 60_000 <= now_ms
    ]
    support, resistance = _swing_levels(recent_15m, result["latest_close"]) if len(recent_15m) >= 20 else ([], [])
    result["support_levels"] = support
    result["resistance_levels"] = resistance

    for label, minutes in (("1m", 1), ("5m", 5), ("15m", 15)):
        frame = candles if minutes == 1 else [
            x for x in _aggregate_candles(candles, minutes)
            if int(x.get("tick_ms") or 0) + minutes * 60_000 <= now_ms
        ]
        frame = frame[-60:]
        closes = [float(x["close"]) for x in frame if x.get("close") is not None]
        if len(closes) < 60 or not _has_contiguous_bars(frame, minutes, 60):
            result["timeframes"].append({
                "timeframe": label, "status": "INSUFFICIENT_DATA",
                "candles": len(closes), "ema20": None, "ema50": None, "rsi14": None,
                "bias": "UNAVAILABLE", "score": 0.0,
            })
            continue
        ema20, ema50, rsi14 = _ema(closes, 20), _ema(closes, 50), _rsi(closes)
        trend = 1 if ema20 > ema50 else -1
        momentum = 1 if rsi14 >= 55 else -1 if rsi14 <= 45 else 0
        score = 0.65 * trend + 0.35 * momentum
        bias = "BULLISH" if score > 0.25 else "BEARISH" if score < -0.25 else "MIXED"
        result["timeframes"].append({
            "timeframe": label, "status": "PARTIAL", "candles": len(closes),
            "ema20": ema20, "ema50": ema50, "rsi14": rsi14,
            "bias": bias, "score": score,
        })
    return result


def analyze_technical(context):
    snapshot = technical_snapshot(context)
    frames = [x for x in snapshot["timeframes"] if x["status"] == "PARTIAL"]
    if not snapshot["fresh"] or len(frames) < 2:
        return _report("Technical analysis", "INSUFFICIENT_DATA",
                       limitations=["Need fresh 1m data and at least 60 candles on two timeframes; 5m/15m are aggregated from the stored 1m feed."])
    weights = {"1m": 0.25, "5m": 0.35, "15m": 0.40}
    weight_total = sum(weights[x["timeframe"]] for x in frames)
    score = sum(x["score"] * weights[x["timeframe"]] for x in frames) / weight_total
    labels = {x["bias"] for x in frames}
    bias = "BULLISH MULTI-TF" if score > 0.25 else "BEARISH MULTI-TF" if score < -0.25 else "MIXED MULTI-TF"
    evidence = [
        f'{x["timeframe"]}: {x["bias"]}; EMA20 {x["ema20"]:,.2f}; EMA50 {x["ema50"]:,.2f}; RSI14 {x["rsi14"]:.1f}; candles {x["candles"]}'
        for x in frames
    ]
    if snapshot["vwap_24h"] is not None:
        relation = "above" if snapshot["latest_close"] >= snapshot["vwap_24h"] else "below"
        evidence.append(f'Latest close {relation} 24h volume-weighted VWAP: {snapshot["vwap_24h"]:,.2f}')
    else:
        evidence.append("24h VWAP unavailable: no usable volume in retained candles.")
    if snapshot.get("support_levels"):
        evidence.append("Nearest 15m swing support levels: " + ", ".join(f"{x:,.2f}" for x in snapshot["support_levels"]))
    if snapshot.get("resistance_levels"):
        evidence.append("Nearest 15m swing resistance levels: " + ", ".join(f"{x:,.2f}" for x in snapshot["resistance_levels"]))
    limitations = [
        "5m and 15m candles are aggregated from the 1m perpetual feed, not separate exchange endpoints.",
        "VWAP is a rolling 24h candle-volume estimate, not session VWAP.",
        "Swing levels are simple 15m pivot estimates, not validated institutional support/resistance or liquidity pools.",
        "No liquidation map or calibrated forecast is available.",
    ]
    if len(frames) < 3:
        limitations.append("15m timeframe has insufficient history; score is normalized across available timeframes.")
    return _report("Technical analysis", "PARTIAL", bias, score, evidence, limitations)

def _largest_book_wall(levels_json, side):
    try:
        levels = json.loads(levels_json or "{}").get(side) or []
        notionals = []
        for level in levels:
            if len(level) < 2:
                continue
            price, quantity = float(level[0]), float(level[1])
            if price > 0 and quantity > 0:
                notionals.append((price, price * quantity))
        if len(notionals) < 3:
            return None
        typical = median(value for _, value in notionals)
        price, notional = max(notionals, key=lambda item: item[1])
        ratio = notional / typical if typical > 0 else 0
        if notional < 10_000 or ratio < 3:
            return None
        return price, notional, ratio
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def analyze_liquidity(context):
    book = context.get("orderbook")
    if not book or not _fresh(book.get("observed_at_ms"), 60):
        return _report("Liquidity intelligence", "INSUFFICIENT_DATA",
                       limitations=["No fresh ETH perpetual depth snapshot."])
    imbalance = book.get("imbalance")
    if imbalance is None:
        return _report("Liquidity intelligence", "INSUFFICIENT_DATA")
    score = max(-1.0, min(1.0, float(imbalance) * 2.5))
    bias = "BID DEPTH HEAVIER" if score > 0.15 else "ASK DEPTH HEAVIER" if score < -0.15 else "BALANCED DEPTH"
    evidence = [
        f"Top-20 bid depth: ${float(book.get('bid_depth_usd') or 0):,.0f}",
        f"Top-20 ask depth: ${float(book.get('ask_depth_usd') or 0):,.0f}",
        f"Depth imbalance: {float(imbalance):+.1%}",
        f"Quoted spread: {float(book.get('spread_bps') or 0):.2f} bps",
    ]
    bid_wall = _largest_book_wall(book.get("levels_json"), "bids")
    ask_wall = _largest_book_wall(book.get("levels_json"), "asks")
    if bid_wall:
        evidence.append(f"Large bid wall: ${bid_wall[1]:,.0f} at ${bid_wall[0]:,.2f} ({bid_wall[2]:.1f}× median level)")
    if ask_wall:
        evidence.append(f"Large ask wall: ${ask_wall[1]:,.0f} at ${ask_wall[0]:,.2f} ({ask_wall[2]:.1f}× median level)")
    return _report("Liquidity intelligence", "PARTIAL", bias, score, evidence,
                   ["Displayed depth can be cancelled and is not proof of resting intent.",
                    "Wall sizes are snapshots of the top-20 book and can disappear; sweep history is unavailable."])


def _recent_oi_snapshots(snapshots, max_age_seconds=60 * 60, latest_max_age_seconds=180):
    """Return a bounded OI comparison window only when its newest sample is fresh."""
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    cutoff = now_ms - max_age_seconds * 1000
    rows = []
    for row in snapshots or []:
        try:
            stamp = int(row.get("observed_at_ms") or 0)
        except (TypeError, ValueError):
            continue
        if cutoff <= stamp <= now_ms:
            rows.append(row)
    rows.sort(key=lambda row: int(row.get("observed_at_ms") or 0))
    if len(rows) < 2 or now_ms - int(rows[-1].get("observed_at_ms") or 0) > latest_max_age_seconds * 1000:
        return []
    return rows


def analyze_futures(context):
    ticker = context.get("ticker")
    snapshots = _recent_oi_snapshots(context.get("snapshots"))
    if not ticker or not _fresh(ticker.get("observed_at_ms"), 90):
        return _report("Futures & leverage", "INSUFFICIENT_DATA",
                       limitations=["No fresh ETH perpetual ticker snapshot."])
    mark, index = ticker.get("mark_price"), ticker.get("index_price")
    funding = ticker.get("funding_8h")
    basis = ((float(mark) - float(index)) / float(index)) if mark and index else None
    oi_change = None
    if len(snapshots) >= 2:
        first, last = snapshots[0].get("open_interest"), snapshots[-1].get("open_interest")
        if first and last:
            oi_change = (float(last) - float(first)) / float(first)
    components = []
    if basis is not None:
        components.append(max(-1.0, min(1.0, basis / 0.002)))
    if funding is not None:
        components.append(max(-1.0, min(1.0, -float(funding) / 0.0005)))
    if oi_change is not None:
        components.append(max(-1.0, min(1.0, oi_change / 0.03)))
    # Binance USD-M aggressor flow is a separate evidence input from Deribit
    # funding/basis/OI. It is included only while the trade tape is fresh.
    futures_flow = context.get("futures_flow") or {}
    flow_stamp = futures_flow.get("last_trade_ms")
    futures_buy = float(futures_flow.get("buy_usd") or 0)
    futures_sell = float(futures_flow.get("sell_usd") or 0)
    futures_total = futures_buy + futures_sell
    if flow_stamp and _fresh(flow_stamp, 120) and futures_total > 0:
        futures_flow_score = max(-1.0, min(1.0, (futures_buy - futures_sell) / futures_total))
        components.append(futures_flow_score)
    if not components:
        return _report("Futures & leverage", "INSUFFICIENT_DATA",
                       limitations=["Ticker lacks usable basis, funding and OI history."])
    score = sum(components) / len(components)
    label = "LONG-LEANING CONDITIONS" if score > 0.2 else "SHORT-LEANING CONDITIONS" if score < -0.2 else "MIXED LEVERAGE"
    evidence = []
    if basis is not None: evidence.append(f"Perpetual basis vs index: {basis:+.3%}")
    if funding is not None: evidence.append(f"8h funding: {float(funding):+.5%}")
    if oi_change is not None: evidence.append(f"Observed OI change over fresh snapshots (last 60m): {oi_change:+.2%}")
    if flow_stamp and _fresh(flow_stamp, 120) and futures_total > 0:
        evidence.append(f"Binance USD-M ETHUSDT aggressor net flow · 60m: ${futures_buy-futures_sell:+,.0f} (buy ${futures_buy:,.0f} / sell ${futures_sell:,.0f})")
    alignment = (context.get("spot_futures_alignment") or {}).get("15m") or {}
    if alignment.get("alignment"):
        evidence.append("Binance spot/futures 15m flow: " + str(alignment["alignment"]))
    return _report("Futures & leverage", "PARTIAL", label, score, evidence,
                   ["Funding/basis/OI are positioning context, not proof of net long or short inventory.",
                    "Liquidation feed and longer historical OI series are not connected.",
                    "OI comparison is omitted unless its newest snapshot is no older than 3 minutes and samples span the last 60 minutes."])



def _btc_eth_return_correlation(context):
    eth = {int(x["tick_ms"]): float(x["close"]) for x in context.get("candles") or []
           if x.get("tick_ms") is not None and x.get("close") is not None}
    btc = {int(x["tick_ms"]): float(x["close"]) for x in context.get("btc_candles") or []
           if x.get("tick_ms") is not None and x.get("close") is not None}
    common = sorted(set(eth).intersection(btc))
    if len(common) < 61 or not _fresh(common[-1], 180):
        return None, len(common)
    eth_returns, btc_returns = [], []
    for previous, current in zip(common, common[1:]):
        if current - previous != 60_000:
            continue
        if eth[previous] > 0 and btc[previous] > 0:
            eth_returns.append((eth[current] / eth[previous]) - 1)
            btc_returns.append((btc[current] / btc[previous]) - 1)
    if len(eth_returns) < 60:
        return None, len(common)
    try:
        from statistics import correlation, StatisticsError
        return correlation(eth_returns, btc_returns), len(common)
    except (StatisticsError, ValueError, ZeroDivisionError):
        return None, len(common)


def analyze_spot_macro(context):
    flow = context.get("spot_flow") or {}
    last_trade = flow.get("last_trade_ms")
    fresh_flow = bool(last_trade and _fresh(last_trade, 120))
    buy = float(flow.get("buy_usd") or 0) if fresh_flow else 0.0
    sell = float(flow.get("sell_usd") or 0) if fresh_flow else 0.0
    total = buy + sell
    score = max(-1.0, min(1.0, (buy - sell) / total)) if total > 0 else 0.0
    correlation_value, matched = _btc_eth_return_correlation(context)
    evidence = []
    limitations = [
        "Binance spot tape is one venue, not total market demand or exchange netflows.",
        "ETF flows, wallet/exchange netflows and macro-event feeds remain unavailable.",
    ]
    if fresh_flow and total > 0:
        label = "BUY-AGGRESSOR SPOT" if score > 0.12 else "SELL-AGGRESSOR SPOT" if score < -0.12 else "BALANCED SPOT FLOW"
        evidence.extend([
            f"Binance ETHUSDT spot buy-aggressor notional · 60m: ${buy:,.0f}",
            f"Binance ETHUSDT spot sell-aggressor notional · 60m: ${sell:,.0f}",
            f"Spot trades sampled: {int(flow.get('trade_count') or 0)}",
        ])
    else:
        label = "BTC CORRELATION CONTEXT ONLY"
        limitations.append("No fresh Binance ETHUSDT spot trade flow in the last two minutes.")
    if correlation_value is not None:
        evidence.append(f"BTC/ETH 1m return correlation · matched candles: {matched}: {correlation_value:+.3f}")
        limitations.append("BTC correlation is contextual co-movement, not a directional ETH signal.")
    else:
        limitations.append(f"BTC/ETH correlation unavailable: need at least 60 matched 1m return observations (matched candles: {matched}).")
    # BTC correlation is context only. It must not make this independent
    # confirmation domain usable when fresh ETH spot aggressor flow is absent.
    if not fresh_flow or total <= 0:
        return _report("Spot & macro", "INSUFFICIENT_DATA", label, 0.0, evidence, limitations)
    return _report("Spot & macro", "PARTIAL", label, score, evidence, limitations)


def analyze_liquidations(context):
    data = context.get("liquidations") or {}
    last_event = data.get("last_event_ms")
    if not last_event or not _fresh(last_event, 300):
        return _report("Liquidation intelligence", "INSUFFICIENT_DATA",
                       limitations=["No fresh Binance ETHUSDT futures liquidation events in the last five minutes."])
    buy = float(data.get("buy_usd") or 0)
    sell = float(data.get("sell_usd") or 0)
    count = int(data.get("event_count") or 0)
    if count <= 0:
        return _report("Liquidation intelligence", "INSUFFICIENT_DATA")
    if buy > sell * 1.15:
        bias = "SHORT LIQUIDATIONS DOMINANT"
    elif sell > buy * 1.15:
        bias = "LONG LIQUIDATIONS DOMINANT"
    else:
        bias = "BALANCED LIQUIDATION FLOW"
    return _report("Liquidation intelligence", "PARTIAL", bias, 0.0,
                   [f"Forced-buy notional (short positions liquidated) · 60m: ${buy:,.0f}",
                    f"Forced-sell notional (long positions liquidated) · 60m: ${sell:,.0f}",
                    f"Observed Binance liquidation events · 60m: {count}"],
                   ["Binance USD-M ETHUSDT is one venue and the public force-order stream is a sampled event feed, not all-market liquidation volume.",
                    "Liquidation imbalance is descriptive and is not used as a standalone bullish/bearish score.",
                    "Price-level bins are not a full liquidation heatmap or prediction of future liquidation clusters."])


def build_market_reports(context):
    return {
        "technical": analyze_technical(context),
        "liquidity": analyze_liquidity(context),
        "futures": analyze_futures(context),
        "spot_macro": analyze_spot_macro(context),
        "liquidations": analyze_liquidations(context),
    }

"""Independent market-feed specialists for ETH technical, liquidity and leverage evidence."""
from datetime import datetime, timezone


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
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = sum(max(x, 0) for x in changes[-period:]) / period
    losses = sum(max(-x, 0) for x in changes[-period:]) / period
    if losses == 0:
        return 100.0 if gains else 50.0
    rs = gains / losses
    return 100 - 100 / (1 + rs)


def analyze_technical(context):
    candles = context.get("candles") or []
    candles = [x for x in candles if x.get("close") is not None]
    if len(candles) < 60 or not _fresh(candles[-1].get("tick_ms"), 180):
        return _report("Technical analysis", "INSUFFICIENT_DATA",
                       limitations=["Need at least 60 fresh one-minute ETH perpetual candles."])
    closes = [float(x["close"]) for x in candles]
    fast, slow, rsi = _ema(closes, 20), _ema(closes, 50), _rsi(closes)
    if fast is None or slow is None or rsi is None:
        return _report("Technical analysis", "INSUFFICIENT_DATA")
    trend = 1 if fast > slow else -1
    momentum = 1 if rsi >= 55 else -1 if rsi <= 45 else 0
    score = 0.65 * trend + 0.35 * momentum
    bias = "BULLISH STRUCTURE" if score > 0.25 else "BEARISH STRUCTURE" if score < -0.25 else "MIXED"
    return _report("Technical analysis", "PARTIAL", bias, score,
                   [f"Latest 1m close: {closes[-1]:,.2f}",
                    f"EMA20: {fast:,.2f}; EMA50: {slow:,.2f}",
                    f"RSI14: {rsi:.1f}; candles: {len(closes)}"],
                   ["Indicators are descriptive, not a standalone forecast.",
                    "One-minute candles do not replace multi-timeframe structure, VWAP or validated support/resistance."])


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
    return _report("Liquidity intelligence", "PARTIAL", bias, score,
                   [f"Top-20 bid depth: ${float(book.get('bid_depth_usd') or 0):,.0f}",
                    f"Top-20 ask depth: ${float(book.get('ask_depth_usd') or 0):,.0f}",
                    f"Depth imbalance: {float(imbalance):+.1%}",
                    f"Quoted spread: {float(book.get('spread_bps') or 0):.2f} bps"],
                   ["Displayed depth can be cancelled and is not proof of resting intent.",
                    "Sweep history and liquidation clusters are not yet available."])


def analyze_futures(context):
    ticker = context.get("ticker")
    snapshots = context.get("snapshots") or []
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
    if not components:
        return _report("Futures & leverage", "INSUFFICIENT_DATA",
                       limitations=["Ticker lacks usable basis, funding and OI history."])
    score = sum(components) / len(components)
    label = "LONG-LEANING CONDITIONS" if score > 0.2 else "SHORT-LEANING CONDITIONS" if score < -0.2 else "MIXED LEVERAGE"
    evidence = []
    if basis is not None: evidence.append(f"Perpetual basis vs index: {basis:+.3%}")
    if funding is not None: evidence.append(f"8h funding: {float(funding):+.5%}")
    if oi_change is not None: evidence.append(f"Observed OI change in retained window: {oi_change:+.2%}")
    return _report("Futures & leverage", "PARTIAL", label, score, evidence,
                   ["Funding/basis/OI are positioning context, not proof of net long or short inventory.",
                    "Liquidation feed and longer historical OI series are not connected."])



def analyze_spot_macro(context):
    flow = context.get("spot_flow") or {}
    last_trade = flow.get("last_trade_ms")
    if not last_trade or not _fresh(last_trade, 120):
        return _report("Spot & macro", "INSUFFICIENT_DATA",
                       limitations=["No fresh Binance ETHUSDT spot trade flow in the last two minutes."])
    buy = float(flow.get("buy_usd") or 0)
    sell = float(flow.get("sell_usd") or 0)
    total = buy + sell
    if total <= 0:
        return _report("Spot & macro", "INSUFFICIENT_DATA")
    score = max(-1.0, min(1.0, (buy - sell) / total))
    label = "BUY-AGGRESSOR SPOT" if score > 0.12 else "SELL-AGGRESSOR SPOT" if score < -0.12 else "BALANCED SPOT FLOW"
    return _report("Spot & macro", "PARTIAL", label, score,
                   [f"Binance ETHUSDT spot buy-aggressor notional · 60m: ${buy:,.0f}",
                    f"Binance ETHUSDT spot sell-aggressor notional · 60m: ${sell:,.0f}",
                    f"Spot trades sampled: {int(flow.get('trade_count') or 0)}"],
                   ["One exchange's spot tape is not total market demand or exchange netflows.",
                    "ETF flows, wallet/exchange flows, BTC correlation and macro-event feed remain unavailable."])


def build_market_reports(context):
    return {
        "technical": analyze_technical(context),
        "liquidity": analyze_liquidity(context),
        "futures": analyze_futures(context),
        "spot_macro": analyze_spot_macro(context),
    }

"""Early-warning ETH setup detector.

This module searches for pre-breakout/pre-breakdown conditions. It is deliberately
separate from the confirmed directional controller: a watch is not a trade signal.
Only observed public-feed evidence is used; no institutional intent is inferred.
"""
from statistics import mean
from datetime import datetime, timezone


def _num(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _fresh(timestamp_ms, max_age_seconds):
    stamp = _num(timestamp_ms)
    if not stamp:
        return False
    age = datetime.now(timezone.utc).timestamp() - stamp / 1000
    return 0 <= age <= max_age_seconds


def _recent_oi_snapshots(snapshots, max_age_seconds=60 * 60, latest_max_age_seconds=180):
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    rows = []
    for row in snapshots or []:
        try:
            stamp = int(row.get("observed_at_ms") or 0)
        except (TypeError, ValueError):
            continue
        if now_ms - max_age_seconds * 1000 <= stamp <= now_ms:
            rows.append(row)
    rows.sort(key=lambda row: int(row.get("observed_at_ms") or 0))
    if len(rows) < 2 or now_ms - int(rows[-1].get("observed_at_ms") or 0) > latest_max_age_seconds * 1000:
        return []
    return rows


def evaluate_leading_setup(context):
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    # Candle timestamps are interval starts; ignore the unfinished current minute.
    candles = sorted(
        [x for x in (context.get("candles") or [])
         if _num(x.get("close")) is not None
         and int(x.get("tick_ms") or 0) + 60_000 <= now_ms],
        key=lambda x: int(x.get("tick_ms") or 0),
    )
    result = {
        "stage": "NO_SETUP", "bias": "NEUTRAL", "score": 0.0,
        "early_warning": False, "evidence": [], "risks": [],
        "invalidation": "No valid early setup identified.",
        "freshness": "UNAVAILABLE",
    }
    if len(candles) < 43 or not _fresh(candles[-1].get("tick_ms"), 180):
        result["risks"].append("Need at least 43 recent 1m candles (20 prior range candles, 20 compression-baseline candles and a 3-candle acceptance window) with a fresh last candle.")
        return result

    # A count of 43 is not enough if the feed has gaps or duplicate timestamps:
    # the range and three-candle acceptance windows must represent consecutive minutes.
    window = candles[-43:]
    stamps = [int(row.get("tick_ms") or 0) for row in window]
    if any(stamps[i] - stamps[i - 1] != 60_000 for i in range(1, len(stamps))):
        result["risks"].append("Recent 1m candle history has gaps or duplicate timestamps; breakout and compression checks are withheld until 43 consecutive completed minutes are available.")
        return result
    candles = window

    closes = [_num(x.get("close")) for x in candles]
    # Some test/backfill sources expose close-only candles; use close as a conservative
    # fallback range rather than failing the whole controller evaluation.
    highs = [_num(x.get("high")) if _num(x.get("high")) is not None else _num(x.get("close")) for x in candles]
    lows = [_num(x.get("low")) if _num(x.get("low")) is not None else _num(x.get("close")) for x in candles]
    volumes = [_num(x.get("volume")) or 0.0 for x in candles]
    last = closes[-1]
    # Keep the last three candles out of the reference range so we can test
    # breakout acceptance/rejection against the same fixed 20-candle boundary.
    recent_high = max(x for x in highs[-23:-3] if x is not None)
    recent_low = min(x for x in lows[-23:-3] if x is not None)
    prior_high = max(x for x in highs[-43:-23] if x is not None)
    prior_low = min(x for x in lows[-43:-23] if x is not None)
    range_pct = (recent_high - recent_low) / last if last else 0.0
    prior_range_pct = (prior_high - prior_low) / last if last else 0.0
    volume_recent = mean(volumes[-3:])
    volume_base = mean(volumes[-18:-3]) if mean(volumes[-18:-3]) > 0 else 0.0
    volume_ratio = volume_recent / volume_base if volume_base else None

    score = 0.0
    evidence = []
    risks = []
    # Volatility contraction can precede expansion; it has no direction by itself.
    compression = prior_range_pct > 0 and range_pct <= prior_range_pct * 0.78
    if compression:
        evidence.append(f"Range compression: latest 20m range {range_pct:.2%} vs prior 20m {prior_range_pct:.2%}.")
    else:
        risks.append("No clear short-term range compression; setup may already be expanding.")

    # Pressure building near an edge, without a completed close outside the range.
    upper_distance = (recent_high - last) / last if last else 1
    lower_distance = (last - recent_low) / last if last else 1
    near_resistance = 0 <= upper_distance <= 0.0035
    near_support = 0 <= lower_distance <= 0.0035
    if near_resistance and last <= recent_high:
        score += 0.18
        evidence.append(f"Price is {upper_distance:.2%} below the recent 20m high; upside trigger is nearby, not yet confirmed.")
    if near_support and last >= recent_low:
        score -= 0.18
        evidence.append(f"Price is {lower_distance:.2%} above the recent 20m low; downside trigger is nearby, not yet confirmed.")

    if volume_ratio is not None:
        evidence.append(f"Recent 5m candle-volume / prior 15m average: {volume_ratio:.2f}x.")
        if volume_ratio >= 1.25:
            # Increased participation supports pressure but is not directional alone.
            if near_resistance:
                score += 0.12
            elif near_support:
                score -= 0.12
    else:
        risks.append("Volume baseline unavailable.")

    flow = context.get("spot_flow") or {}
    if _fresh(flow.get("last_trade_ms"), 120):
        buy = _num(flow.get("buy_usd")) or 0.0
        sell = _num(flow.get("sell_usd")) or 0.0
        total = buy + sell
        if total >= 10000:
            flow_imbalance = (buy - sell) / total
            evidence.append(f"Fresh Binance spot aggressor imbalance: {flow_imbalance:+.1%} over the retained window.")
            if flow_imbalance >= 0.15:
                score += 0.22
            elif flow_imbalance <= -0.15:
                score -= 0.22
        else:
            risks.append("Spot tape is fresh but observed notional is too small for directional confirmation.")
    else:
        risks.append("Fresh spot aggressor flow unavailable; early directional confidence reduced.")

    ticker = context.get("ticker") or {}
    snapshots = _recent_oi_snapshots(context.get("snapshots"))
    if _fresh(ticker.get("observed_at_ms"), 90) and len(snapshots) >= 2:
        first_oi = _num(snapshots[0].get("open_interest"))
        last_oi = _num(snapshots[-1].get("open_interest"))
        funding = _num(ticker.get("funding_8h"))
        if first_oi and last_oi and first_oi > 0:
            oi_change = (last_oi - first_oi) / first_oi
            evidence.append(f"Perpetual OI change over fresh snapshots (last 60m): {oi_change:+.2%}.")
            if oi_change >= 0.01 and funding is not None and abs(funding) <= 0.0005:
                if near_resistance:
                    score += 0.16
                elif near_support:
                    score -= 0.16
                evidence.append("OI is expanding while funding remains moderate; leverage build is a watch clue, not proof of direction.")
            elif oi_change >= 0.03:
                risks.append("Rapid OI expansion can increase squeeze/liquidation risk.")
        else:
            risks.append("Comparable perpetual OI snapshots unavailable.")
    else:
        risks.append("Fresh futures positioning context unavailable.")

    book = context.get("orderbook") or {}
    if _fresh(book.get("observed_at_ms"), 60) and _num(book.get("imbalance")) is not None:
        imbalance = _num(book.get("imbalance"))
        evidence.append(f"Fresh top-of-book depth imbalance: {imbalance:+.1%}; displayed depth can be cancelled.")
        if imbalance >= 0.18 and near_resistance:
            score += 0.12
        elif imbalance <= -0.18 and near_support:
            score -= 0.12
    else:
        risks.append("Fresh order-book depth unavailable.")

    # Separate a one-candle break attempt from acceptance and rejection.
    upper_trigger = recent_high * 1.0005
    lower_trigger = recent_low * 0.9995
    test_closes = closes[-3:]
    upside_closes = sum(value > upper_trigger for value in test_closes)
    downside_closes = sum(value < lower_trigger for value in test_closes)
    failed_upside = any(value > upper_trigger for value in test_closes[:-1]) and last <= recent_high
    failed_downside = any(value < lower_trigger for value in test_closes[:-1]) and last >= recent_low

    if failed_upside or failed_downside:
        result["stage"] = "FAILED_BREAKOUT"
        result["bias"] = "BEARISH" if failed_upside else "BULLISH"
        result["score"] = round(max(-1.0, min(1.0, score)), 3)
        result["early_warning"] = False
        result["evidence"] = evidence + [
            "A recent close moved beyond the reference range but price returned inside it; this is classified as a rejected breakout attempt."
        ]
        result["risks"] = risks + [
            "Rejection can precede a reversal but is not confirmation by itself; wait for fresh follow-through."
        ]
        result["invalidation"] = (
            f"Failed upside-break thesis invalid if price reclaims and holds above {recent_high:,.2f}."
            if failed_upside else
            f"Failed downside-break thesis invalid if price loses and holds below {recent_low:,.2f}."
        )
        result["freshness"] = "FRESH"
        return result

    breakout_attempt = last > upper_trigger
    breakdown_attempt = last < lower_trigger
    if breakout_attempt or breakdown_attempt:
        direction = "BULLISH" if breakout_attempt else "BEARISH"
        accepted_closes = upside_closes if breakout_attempt else downside_closes
        accepted = accepted_closes >= 2 and volume_ratio is not None and volume_ratio >= 1.25
        result["stage"] = "CONFIRMED_OR_EXTENDED" if accepted else "BREAKOUT_ATTEMPT"
        result["bias"] = direction
        result["score"] = round(max(-1.0, min(1.0, score)), 3)
        result["early_warning"] = False
        result["evidence"] = evidence + [
            f"{accepted_closes}/3 recent closes are beyond the reference range; recent-volume ratio is {volume_ratio:.2f}x."
            if volume_ratio is not None else
            f"{accepted_closes}/3 recent closes are beyond the reference range; volume confirmation is unavailable."
        ]
        result["risks"] = risks + ([] if accepted else [
            "Breakout is not accepted yet: require at least 2 of 3 closes beyond the range and 1.25x recent-volume confirmation."
        ])
        result["invalidation"] = (
            f"Bullish attempt invalid if price closes back below {recent_high:,.2f}."
            if breakout_attempt else
            f"Bearish attempt invalid if price closes back above {recent_low:,.2f}."
        )
        result["freshness"] = "FRESH"
        return result

    if score >= 0.28:
        bias = "BULLISH"
    elif score <= -0.28:
        bias = "BEARISH"
    else:
        bias = "NEUTRAL"
    has_edge = near_resistance if bias == "BULLISH" else near_support if bias == "BEARISH" else False
    if bias != "NEUTRAL" and has_edge and compression:
        stage = "BUILDING"
        early = True
    elif compression and (near_resistance or near_support):
        stage = "WATCH"
        early = False
    else:
        stage = "NO_SETUP"
        early = False
    risk_reward = None
    if bias in ("BULLISH", "BEARISH"):
        trigger = recent_high if bias == "BULLISH" else recent_low
        stop = recent_low if bias == "BULLISH" else recent_high
        risk = abs(trigger - stop)
        if risk > 0:
            target = trigger + risk if bias == "BULLISH" else trigger - risk
            risk_reward = {
                "entry_trigger": round(trigger, 2),
                "invalidation_price": round(stop, 2),
                "measured_move_target": round(target, 2),
                "risk_pct": round(risk / trigger * 100, 3) if trigger else None,
                "reward_pct": round(risk / trigger * 100, 3) if trigger else None,
                "risk_reward_ratio": 1.0,
                "method": "Illustrative 1x compressed-range-height measured move; not a forecast or trade instruction.",
            }
    result.update({
        "stage": stage, "bias": bias, "score": round(max(-1.0, min(1.0, score)), 3),
        "early_warning": early, "evidence": evidence, "risks": risks,
        "risk_reward": risk_reward,
        "invalidation": (
            f"Bullish watch invalid if price loses the compressed-range low ({recent_low:,.2f})."
            if bias == "BULLISH" else
            f"Bearish watch invalid if price reclaims the compressed-range high ({recent_high:,.2f})."
            if bias == "BEARISH" else
            "No directional setup; reassess after a range-edge test with fresh spot/futures confirmation."
        ),
        "freshness": "FRESH",
    })
    if not evidence:
        result["risks"].append("No meaningful pre-breakout evidence available.")
    return result

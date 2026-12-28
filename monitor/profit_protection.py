"""Rule-based profit-protection prompts when an established ETH move weakens.

Percentages are suggested trims of the open position, not price targets,
guaranteed exits, or automated orders. The module requires a detectable move
and counts distinct weakening clues rather than reacting to one noisy candle.
"""
from datetime import datetime, timezone


def _f(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _fresh(timestamp_ms, seconds):
    stamp = _f(timestamp_ms)
    if not stamp:
        return False
    age = datetime.now(timezone.utc).timestamp() - stamp / 1000
    return 0 <= age <= seconds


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


def _impulse_is_weakening(direction, prior_10m, latest_5m):
    """Compare like-for-like directional impulses; ignore a countertrend prior window."""
    sign = 1.0 if direction == "LONG" else -1.0
    prior_directional = sign * prior_10m
    latest_directional = sign * latest_5m
    if prior_directional <= 0:
        return False
    # Convert the preceding 10m return to an equivalent 5m rate before comparing.
    prior_5m_equivalent = (1.0 + prior_directional) ** 0.5 - 1.0
    return latest_directional < prior_5m_equivalent * 0.35


def evaluate_profit_booking(context):
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    # Candle timestamps are interval starts; ignore the unfinished current minute.
    candles = sorted(
        [x for x in (context.get("candles") or [])
         if _f(x.get("close")) is not None
         and int(x.get("tick_ms") or 0) + 60_000 <= now_ms],
        key=lambda x: int(x.get("tick_ms") or 0),
    )
    result = {
        "status": "WAITING_FOR_MOVE", "move_direction": "UNKNOWN",
        "book_percent": 0, "weakness_score": 0, "warnings": [],
        "evidence": [], "remaining_position_percent": 100,
        "note": "No trim recommendation until a directional move and weakening evidence are observable.",
    }
    if len(candles) < 35 or not _fresh(candles[-1].get("tick_ms"), 180):
        result["warnings"].append("Insufficient fresh 1m candle history.")
        return result

    # A count alone does not prove that the 30m move and 5m impulses are
    # measured over continuous minutes. Withhold prompts on gaps or duplicates.
    window = candles[-35:]
    stamps = [int(row.get("tick_ms") or 0) for row in window]
    if any(stamps[i] - stamps[i - 1] != 60_000 for i in range(1, len(stamps))):
        result["warnings"].append("Recent 1m candle history has gaps or duplicate timestamps; profit-protection assessment is withheld until 35 consecutive completed minutes are available.")
        return result
    candles = window

    closes = [_f(x.get("close")) for x in candles]
    current = closes[-1]
    # Compare the established 30m move with the latest 5m impulse.
    base = closes[-31]
    prior_impulse = closes[-6] / closes[-16] - 1 if closes[-16] else 0
    latest_impulse = current / closes[-6] - 1 if closes[-6] else 0
    move_return = current / base - 1 if base else 0
    if abs(move_return) < 0.002:
        result["status"] = "NO_MATERIAL_MOVE"
        result["evidence"].append(f"30m price change is only {move_return:+.2%}; no meaningful move to protect by this rule.")
        return result

    direction = "LONG" if move_return > 0 else "SHORT"
    result["move_direction"] = direction
    weakening = []
    # Price impulse decelerating or reversing. Compare direction-adjusted,
    # like-for-like 5m rates; a countertrend prior window is not evidence of
    # weakening in the established 30m direction.
    if _impulse_is_weakening(direction, prior_impulse, latest_impulse):
        label = "Upside" if direction == "LONG" else "Downside"
        weakening.append(f"{label} impulse has materially decelerated versus the preceding 10m.")
    directional_latest_impulse = latest_impulse if direction == "LONG" else -latest_impulse
    if directional_latest_impulse < 0:
        label = "upward" if direction == "LONG" else "downward"
        weakening.append(f"Latest 5m impulse has turned against the {label} move.")

    # RSI rollover is a separate momentum clue, not sufficient alone.
    changes = [closes[i] - closes[i-1] for i in range(1, len(closes))]
    def rsi(values):
        gains = [max(v, 0) for v in values[-14:]]
        losses = [max(-v, 0) for v in values[-14:]]
        avg_g = sum(gains) / 14
        avg_l = sum(losses) / 14
        if avg_l == 0:
            return 100.0 if avg_g else 50.0
        return 100 - 100 / (1 + avg_g / avg_l)
    rsi_now = rsi(changes)
    rsi_prev = rsi(changes[:-5])
    if direction == "LONG" and rsi_prev - rsi_now >= 7:
        weakening.append(f"RSI momentum rolled over by {rsi_prev-rsi_now:.1f} points.")
    elif direction == "SHORT" and rsi_now - rsi_prev >= 7:
        weakening.append(f"RSI momentum rebounded by {rsi_now-rsi_prev:.1f} points.")

    # Spot flow reversal.
    flow = context.get("spot_flow") or {}
    if _fresh(flow.get("last_trade_ms"), 120):
        buy, sell = _f(flow.get("buy_usd")) or 0, _f(flow.get("sell_usd")) or 0
        total = buy + sell
        if total >= 10000:
            imbalance = (buy - sell) / total
            if direction == "LONG" and imbalance <= -0.20:
                weakening.append(f"Spot aggressor flow is opposing the long move ({imbalance:+.1%}).")
            elif direction == "SHORT" and imbalance >= 0.20:
                weakening.append(f"Spot aggressor flow is opposing the short move ({imbalance:+.1%}).")
    else:
        result["warnings"].append("Spot flow is stale or unavailable; no spot-based profit warning applied.")

    # Depth imbalance reversal. Displayed liquidity is cancellable.
    book = context.get("orderbook") or {}
    if _fresh(book.get("observed_at_ms"), 60) and _f(book.get("imbalance")) is not None:
        imbalance = _f(book.get("imbalance"))
        if direction == "LONG" and imbalance <= -0.20:
            weakening.append(f"Displayed order-book depth has tilted against longs ({imbalance:+.1%}).")
        elif direction == "SHORT" and imbalance >= 0.20:
            weakening.append(f"Displayed order-book depth has tilted against shorts ({imbalance:+.1%}).")
    else:
        result["warnings"].append("Fresh order-book depth unavailable.")

    # Futures leverage deterioration: rapidly growing OI while funding is crowded.
    ticker = context.get("ticker") or {}
    snapshots = _recent_oi_snapshots(context.get("snapshots"))
    if _fresh(ticker.get("observed_at_ms"), 90) and len(snapshots) >= 2:
        first_oi = _f(snapshots[0].get("open_interest"))
        last_oi = _f(snapshots[-1].get("open_interest"))
        funding = _f(ticker.get("funding_8h"))
        if first_oi and last_oi and first_oi > 0 and funding is not None:
            oi_change = (last_oi - first_oi) / first_oi
            crowded_against = (direction == "LONG" and funding >= 0.0008) or (direction == "SHORT" and funding <= -0.0008)
            if oi_change >= 0.02 and crowded_against:
                weakening.append("Open interest is expanding while funding is crowded in the move direction; squeeze risk is elevated.")
    else:
        result["warnings"].append("Fresh futures positioning context unavailable.")

    count = len(weakening)
    # Distinct clues: one warning = protect some; multiple independent warnings
    # progressively increase the suggested trim.
    booking = 0 if count == 0 else 15 if count == 1 else 30 if count == 2 else 50 if count == 3 else 75
    status = "HOLDING_STRENGTH" if count == 0 else "EARLY_WEAKENING" if count == 1 else "BOOK_PARTIAL" if count <= 2 else "DEFENSIVE_TRIM" if count <= 3 else "EXIT_RISK"
    result.update({
        "status": status,
        "book_percent": booking,
        "remaining_position_percent": 100 - booking,
        "weakness_score": count,
        "evidence": [
            f"30m move: {move_return:+.2%}; latest 5m impulse: {latest_impulse:+.2%}; preceding 10m impulse: {prior_impulse:+.2%}.",
            f"RSI14: {rsi_now:.1f} (prior comparison: {rsi_prev:.1f}).",
        ] + weakening,
        "note": (
            f"Rule-based prompt: if your position is aligned with this detected move, consider booking {booking}% of that position and retaining {100-booking}% only if the thesis remains valid."
            if booking else "No independent weakening clues detected by this module; this does not guarantee the move will continue."
        ),
    })
    return result

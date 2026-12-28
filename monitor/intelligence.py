"""Evidence-first ETH market intelligence.

These are deterministic specialist analyzers, not autonomous LLM agents. They
only score evidence present in the local database and explicitly mark missing
feeds. Public OI/prints cannot prove who opened or closed a position.
"""
from collections import defaultdict
from datetime import datetime, timezone
from .market_intelligence import build_market_reports
from .debate import review_specialists
from .leading_signals import evaluate_leading_setup
from .profit_protection import evaluate_profit_booking


def _number(value):
    try:
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _report(name, status, bias="UNAVAILABLE", score=0.0, evidence=None, limitations=None):
    return {
        "agent": name,
        "status": status,
        "bias": bias,
        "score": round(max(-1.0, min(1.0, score)), 3),
        "evidence": evidence or [],
        "limitations": limitations or [],
    }


def _recent_rows(rows, timestamp_field, max_age_seconds):
    """Keep only timestamped observations within a bounded, non-future window."""
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    cutoff = now_ms - max_age_seconds * 1000
    recent = []
    for row in rows or []:
        try:
            stamp = int(row.get(timestamp_field) or 0)
        except (TypeError, ValueError):
            continue
        if cutoff <= stamp <= now_ms:
            recent.append(row)
    return recent


def analyze_options_positioning(instruments, trades, history):
    """Compare persisted OI/IV snapshots and option aggressor prints."""
    # Only recent exchange-timestamped prints and fresh OI snapshots may
    # influence the current options specialist or the risk-review veto.
    trades = _recent_rows(trades, "trade_timestamp", 60 * 60)
    history = _recent_rows(history, "observed_at_ms", 60 * 60)
    changes = defaultdict(list)
    grouped_trades = defaultdict(lambda: {"buy": 0.0, "sell": 0.0, "count": 0})
    by_name = {x.get("instrument"): x for x in instruments}
    for row in history:
        if row.get("instrument"):
            changes[row["instrument"]].append(row)
    for trade in trades:
        name = trade.get("instrument")
        side = (by_name.get(name, {}).get("option_type") or "")
        direction = (trade.get("direction") or "").lower()
        if side in ("C", "P") and direction in ("buy", "sell"):
            grouped_trades[side][direction] += _number(trade.get("usd_size"))
            grouped_trades[side]["count"] += 1

    oi_delta = {"C": 0.0, "P": 0.0}
    oi_start = {"C": 0.0, "P": 0.0}
    oi_end = {"C": 0.0, "P": 0.0}
    comparable = 0
    for name, rows in changes.items():
        rows = sorted(rows, key=lambda x: _number(x.get("observed_at_ms")))
        if len(rows) < 2:
            continue
        first, last = rows[0], rows[-1]
        # A stale final observation cannot establish current positioning.
        if not _recent_rows([last], "observed_at_ms", 180):
            continue
        side = (by_name.get(name, {}).get("option_type") or "")
        if side not in oi_delta:
            continue
        start_oi, end_oi = _number(first.get("open_interest")), _number(last.get("open_interest"))
        if start_oi > 0:
            oi_start[side] += start_oi
            oi_end[side] += end_oi
            comparable += 1

    for side in ("C", "P"):
        if oi_start[side] > 0:
            oi_delta[side] = (oi_end[side] - oi_start[side]) / oi_start[side]

    call = grouped_trades["C"]
    put = grouped_trades["P"]
    total = call["buy"] + call["sell"] + put["buy"] + put["sell"]
    call_share = call["buy"] / (call["buy"] + call["sell"]) if call["buy"] + call["sell"] else None
    put_share = put["buy"] / (put["buy"] + put["sell"]) if put["buy"] + put["sell"] else None
    evidence = [
        f"Comparable contracts with OI history: {comparable}",
        f"Call aggressor buy share: {call_share:.0%}" if call_share is not None else "No classified call prints",
        f"Put aggressor buy share: {put_share:.0%}" if put_share is not None else "No classified put prints",
    ]
    if comparable == 0 and total == 0:
        return _report("Options positioning", "INSUFFICIENT_DATA", evidence=evidence,
                       limitations=["Need at least two persisted OI snapshots per contract and recent trade prints."])
    # This is deliberately a weak directional proxy, never a position-opening label.
    call_pressure = (call_share - 0.5) * 2 if call_share is not None else 0.0
    put_pressure = (put_share - 0.5) * 2 if put_share is not None else 0.0
    oi_pressure = max(-1.0, min(1.0, (oi_delta["C"] - oi_delta["P"]) * 0.5))
    score = max(-1.0, min(1.0, 0.45 * call_pressure - 0.25 * put_pressure + 0.30 * oi_pressure))
    bias = "BULLISH TILT" if score > 0.18 else "BEARISH TILT" if score < -0.18 else "MIXED"
    evidence.extend([
        f"Aggregate call OI change proxy: {oi_delta['C']:+.2%}",
        f"Aggregate put OI change proxy: {oi_delta['P']:+.2%}",
        f"Option aggressor notional observed: ${total:,.0f}",
    ])
    return _report("Options positioning", "PARTIAL", bias, score, evidence,
                   ["OI change does not identify long versus short opening.", "Aggressor direction is not proof of opening/closing.",
                    "OI changes are weighted by the starting OI of contracts with comparable snapshots.",
                    "Only the last 60 minutes of prints and fresh OI observations are considered."])


def analyze_trade_flow(trades):
    trades = _recent_rows(trades, "trade_timestamp", 60 * 60)
    buy = sum(_number(x.get("usd_size")) for x in trades if (x.get("direction") or "").lower() == "buy")
    sell = sum(_number(x.get("usd_size")) for x in trades if (x.get("direction") or "").lower() == "sell")
    total = buy + sell
    if total <= 0:
        return _report("Trade flow", "INSUFFICIENT_DATA", limitations=["No recent classified aggressor notional."])
    share = buy / total
    score = max(-1.0, min(1.0, (share - 0.5) * 2))
    bias = "BUY AGGRESSOR" if score > 0.15 else "SELL AGGRESSOR" if score < -0.15 else "BALANCED"
    return _report("Trade flow", "PARTIAL", bias, score,
                   [f"Buy aggressor notional: ${buy:,.0f}", f"Sell aggressor notional: ${sell:,.0f}",
                    f"Buy share of classified notional: {share:.1%}"],
                   ["Option premium notional is not equivalent to underlying spot demand.",
                    "Aggressor direction is not proof of opening or closing a position.",
                    "Only exchange-timestamped prints from the last 60 minutes are considered.",
                    "No historical bid/ask quote matching or block-trade classification yet."])


def analyze_volatility(history):
    history = _recent_rows(history, "observed_at_ms", 60 * 60)
    by_instrument = defaultdict(list)
    for row in history:
        if row.get("mark_iv") is not None:
            by_instrument[row.get("instrument")].append(row)
    moves = []
    for rows in by_instrument.values():
        rows = sorted(rows, key=lambda x: _number(x.get("observed_at_ms")))
        if len(rows) >= 2 and _recent_rows([rows[-1]], "observed_at_ms", 180):
            moves.append(_number(rows[-1]["mark_iv"]) - _number(rows[0]["mark_iv"]))
    if not moves:
        return _report("Volatility", "INSUFFICIENT_DATA", limitations=["Need repeated IV snapshots for comparable contracts."])
    avg = sum(moves) / len(moves)
    score = max(-1.0, min(1.0, avg / 10.0))
    label = "IV EXPANDING" if avg > 0.5 else "IV COMPRESSING" if avg < -0.5 else "IV STABLE"
    return _report("Volatility", "PARTIAL", label, score,
                   [f"Comparable contracts: {len(moves)}", f"Mean mark-IV change: {avg:+.2f} volatility points"],
                   ["Not delta-matched skew or a complete term structure.", "IV movement alone is not directional.",
                    "Only the last 60 minutes of history with a fresh latest observation are considered."])


def build_intelligence(instruments, trades, history, market_context=None):
    market_context = market_context or {}
    market_reports = build_market_reports(market_context)
    leading_signal = evaluate_leading_setup(market_context)
    profit_booking = evaluate_profit_booking(market_context)
    reports = [
        analyze_options_positioning(instruments, trades, history),
        analyze_trade_flow(trades),
        market_reports["technical"],
        market_reports["liquidity"],
        market_reports["futures"],
        analyze_volatility(history),
        market_reports["spot_macro"],
        market_reports["liquidations"],
    ]

    review = review_specialists(reports)
    reports.append(review["report"])
    # Directional fusion uses independent market domains only; option-derived reports are not double-counted.
    available = [r for r in reports if r["status"] == "PARTIAL" and r["agent"] in {"Technical analysis", "Liquidity intelligence", "Futures & leverage", "Spot & macro"}]
    independent_required = {"Technical analysis", "Futures & leverage", "Spot & macro"}
    missing_critical = sorted(independent_required.intersection(
        r["agent"] for r in reports if r["status"] != "PARTIAL"
    ))
    # ETF, exchange/wallet netflows and macro-event feeds are not integrated.
    # Keep these as explicit coverage limitations; they are not live feeds that
    # can be freshness-checked, so they must not create an unconditional veto.
    directional_score = None
    if review["report"]["status"] == "CONFLICT":
        verdict = "NO RELIABLE SIGNAL"
        confidence = "LOW"
        reason = "Unresolved specialist challenges detected; directional consensus is vetoed until the conflicting evidence is reconciled."
    elif len(available) < 3 or missing_critical:
        verdict = "NO RELIABLE SIGNAL"
        confidence = "LOW"
        reason = "Independent confirmation feeds are missing; options evidence alone is insufficient."
    else:
        # Conservative equal-weight fusion only after independent feeds exist.
        score = sum(r["score"] for r in available) / len(available)
        directional_score = score
        if score >= 0.25:
            verdict, reason = "BULLISH", "Independent evidence is aligned bullish; verify price confirmation and invalidation."
        elif score <= -0.25:
            verdict, reason = "BEARISH", "Independent evidence is aligned bearish; verify price confirmation and invalidation."
        else:
            verdict, reason = "NEUTRAL / CONFLICTED", "Available independent evidence is mixed or weak."
        confidence = "MEDIUM" if abs(score) >= 0.45 and len(available) >= 5 else "LOW"
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "verdict": verdict,
        "confidence": confidence,
        "directional_score": directional_score,
        "independent_domains": len(available),
        "reason": reason,
        "reports": reports,
        "missing_critical_feeds": missing_critical,
        "debate": review,
        "leading_signal": leading_signal,
        "profit_booking": profit_booking,
        "limitations": ["No probability is presented until historical outcomes are backtested.",
                        "No institutional or dealer position is directly observable from these public feeds."],
    }

"""Transparent option-chain analytics calculated from currently tracked OI."""
from datetime import datetime, timezone


def _recent_history(rows, max_age_seconds=60 * 60, latest_max_age_seconds=180):
    """Keep only non-future OI/IV samples from a recent window with a fresh latest sample."""
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    cutoff = now_ms - max_age_seconds * 1000
    recent = []
    for row in rows or []:
        try:
            stamp = int(row.get("observed_at_ms") or 0)
        except (TypeError, ValueError):
            continue
        if cutoff <= stamp <= now_ms:
            recent.append(row)
    recent.sort(key=lambda row: int(row.get("observed_at_ms") or 0))
    if len(recent) < 2 or now_ms - int(recent[-1].get("observed_at_ms") or 0) > latest_max_age_seconds * 1000:
        return []
    return recent




def summarize_contract_history(history):
    """Summarize only independently fresh OI and IV histories for dashboard rows."""
    grouped = {}
    for row in history or []:
        name = row.get("instrument")
        if name:
            grouped.setdefault(name, []).append(row)

    output = []
    for instrument, rows in grouped.items():
        oi_rows = _recent_history(
            [row for row in rows if row.get("open_interest") is not None]
        )
        iv_rows = _recent_history(
            [row for row in rows if row.get("mark_iv") is not None]
        )
        oi_change = oi_change_pct = iv_change = None
        if len(oi_rows) >= 2:
            try:
                first_oi = float(oi_rows[0]["open_interest"])
                last_oi = float(oi_rows[-1]["open_interest"])
                oi_change = last_oi - first_oi
                if first_oi > 0:
                    oi_change_pct = oi_change / first_oi * 100
            except (TypeError, ValueError, KeyError):
                pass
        if len(iv_rows) >= 2:
            try:
                iv_change = float(iv_rows[-1]["mark_iv"]) - float(iv_rows[0]["mark_iv"])
            except (TypeError, ValueError, KeyError):
                pass
        output.append({
            "instrument": instrument,
            "oi_change": oi_change,
            "oi_change_pct": oi_change_pct,
            "iv_change": iv_change,
            "history_samples": max(len(oi_rows), len(iv_rows)),
        })
    return output


def max_pain_by_expiry(instruments, spot=None):
    """Estimate the settlement strike minimizing tracked call/put intrinsic payout.

    OI is used as a relative weight only. Results cover the supplied instrument
    universe and do not imply dealer positioning or predict settlement.
    """
    grouped = {}
    for row in instruments or []:
        expiry = row.get("expiry")
        option_type = (row.get("option_type") or "").upper()
        try:
            strike = float(row.get("strike"))
            oi = float(row.get("open_interest") or 0)
        except (TypeError, ValueError):
            continue
        if not expiry or option_type not in ("C", "P") or strike <= 0 or oi <= 0:
            continue
        grouped.setdefault(expiry, []).append((option_type, strike, oi))

    output = []
    for expiry, rows in sorted(grouped.items()):
        strikes = sorted({strike for _, strike, _ in rows})
        if not strikes:
            continue
        call_oi = sum(oi for side, _, oi in rows if side == "C")
        put_oi = sum(oi for side, _, oi in rows if side == "P")
        # A one-sided chain cannot produce a meaningful two-sided max-pain estimate.
        if call_oi <= 0 or put_oi <= 0:
            continue
        payouts = []
        for settlement in strikes:
            payout = sum(
                oi * max(settlement - strike, 0) if side == "C"
                else oi * max(strike - settlement, 0)
                for side, strike, oi in rows
            )
            payouts.append((payout, settlement))
        min_payout, pain_strike = min(payouts, key=lambda item: (item[0], item[1]))
        output.append({
            "expiry": expiry,
            "contracts": len(rows),
            "call_oi": call_oi,
            "put_oi": put_oi,
            "put_call_oi_ratio": (put_oi / call_oi) if call_oi else None,
            "max_pain_strike": pain_strike,
            "distance_pct": ((pain_strike / float(spot)) - 1) * 100 if spot else None,
            "tracked_oi_payout_index": min_payout,
        })
    return output



def volatility_surface_by_expiry(instruments):
    """Estimate ATM IV and 25-delta risk reversal from currently tracked options."""
    grouped = {}
    for row in instruments or []:
        expiry = row.get("expiry")
        side = (row.get("option_type") or "").upper()
        try:
            delta = float(row.get("delta"))
            iv = float(row.get("mark_iv"))
        except (TypeError, ValueError):
            continue
        if not expiry or side not in ("C", "P") or iv <= 0:
            continue
        grouped.setdefault(expiry, []).append((side, delta, iv))

    output = []
    for expiry, rows in sorted(grouped.items()):
        def nearest(side, target):
            candidates = [(abs(delta - target), iv) for row_side, delta, iv in rows if row_side == side]
            if not candidates:
                return None
            distance, iv = min(candidates, key=lambda item: item[0])
            return iv if distance <= 0.15 else None

        atm_call = nearest("C", 0.50)
        atm_put = nearest("P", -0.50)
        call_25d = nearest("C", 0.25)
        put_25d = nearest("P", -0.25)
        atm_values = [x for x in (atm_call, atm_put) if x is not None]
        if not atm_values and call_25d is None and put_25d is None:
            continue
        output.append({
            "expiry": expiry,
            "atm_call_iv": atm_call,
            "atm_put_iv": atm_put,
            "atm_iv": sum(atm_values) / len(atm_values) if atm_values else None,
            "call_25d_iv": call_25d,
            "put_25d_iv": put_25d,
            "risk_reversal_25d": call_25d - put_25d if call_25d is not None and put_25d is not None else None,
            "contracts_used": len(rows),
        })
    return output



def gamma_concentration_by_strike(instruments, spot=None, limit=15):
    """Rank unsigned gamma × OI concentration; this is not dealer GEX."""
    grouped = {}
    for row in instruments or []:
        expiry = row.get("expiry")
        side = (row.get("option_type") or "").upper()
        try:
            strike = float(row.get("strike"))
            oi = float(row.get("open_interest") or 0)
            gamma = abs(float(row.get("gamma") or 0))
        except (TypeError, ValueError):
            continue
        if not expiry or side not in ("C", "P") or strike <= 0 or oi <= 0 or gamma <= 0:
            continue
        key = (expiry, strike)
        item = grouped.setdefault(key, {"expiry": expiry, "strike": strike, "call_gamma_oi": 0.0, "put_gamma_oi": 0.0})
        item["call_gamma_oi" if side == "C" else "put_gamma_oi"] += gamma * oi

    output = []
    for item in grouped.values():
        item["total_gamma_oi"] = item["call_gamma_oi"] + item["put_gamma_oi"]
        item["distance_pct"] = ((item["strike"] / float(spot)) - 1) * 100 if spot else None
        output.append(item)
    return sorted(output, key=lambda item: item["total_gamma_oi"], reverse=True)[:limit]


def rank_strike_flow(instruments, activity, history, spot=None, limit=30):
    """Rank per-contract aggressor activity alongside retained OI/IV changes.

    The label describes observable tape/OI combinations only. It never claims
    that a buyer or writer opened a position, because every trade has both sides.
    """
    meta = {row.get("instrument"): row for row in (instruments or []) if row.get("instrument")}
    history_by_contract = {}
    for row in history or []:
        name = row.get("instrument")
        if name:
            history_by_contract.setdefault(name, []).append(row)

    ranked = []
    for item in activity or []:
        name = item.get("instrument")
        instrument = meta.get(name, {})
        side = (instrument.get("option_type") or "").upper()
        try:
            strike = float(instrument.get("strike"))
            buy = float(item.get("buy_usd") or 0)
            sell = float(item.get("sell_usd") or 0)
        except (TypeError, ValueError):
            continue
        if side not in ("C", "P") or strike <= 0:
            continue

        total = buy + sell
        imbalance = (buy - sell) / total if total > 0 else 0.0
        samples = _recent_history(history_by_contract.get(name, []))
        oi_change_pct = None
        iv_change = None
        if len(samples) >= 2:
            first, last = samples[0], samples[-1]
            try:
                start_oi = float(first.get("open_interest") or 0)
                end_oi = float(last.get("open_interest") or 0)
                if start_oi > 0:
                    oi_change_pct = (end_oi / start_oi - 1) * 100
            except (TypeError, ValueError):
                pass
            try:
                start_iv, end_iv = float(first.get("mark_iv")), float(last.get("mark_iv"))
                iv_change = end_iv - start_iv
            except (TypeError, ValueError):
                pass

        if oi_change_pct is None:
            signal = "FLOW ONLY · OI HISTORY INSUFFICIENT"
        elif oi_change_pct >= 1:
            if imbalance >= 0.15:
                signal = "OI BUILD · BUY AGGRESSOR DOMINANT"
            elif imbalance <= -0.15:
                signal = "OI BUILD · SELL AGGRESSOR DOMINANT"
            else:
                signal = "OI BUILD · AGGRESSOR MIXED"
        elif oi_change_pct <= -1:
            if imbalance >= 0.15:
                signal = "OI REDUCTION · BUY AGGRESSOR DOMINANT"
            elif imbalance <= -0.15:
                signal = "OI REDUCTION · SELL AGGRESSOR DOMINANT"
            else:
                signal = "OI REDUCTION · AGGRESSOR MIXED"
        else:
            signal = "NO MATERIAL OI CHANGE"

        quality = "LOW"
        if total >= 25000 and oi_change_pct is not None:
            quality = "MODERATE"
        if total >= 100000 and oi_change_pct is not None and abs(oi_change_pct) >= 1:
            quality = "STRONG OBSERVATIONAL EVIDENCE"

        distance = ((strike / float(spot)) - 1) * 100 if spot else None
        # Rank observed activity, not inferred institutional intent.
        rank_score = abs(imbalance) * min(total / 25000, 4) + min(abs(oi_change_pct or 0) / 10, 2)
        ranked.append({
            "instrument": name,
            "expiry": instrument.get("expiry"),
            "option_type": side,
            "strike": strike,
            "distance_pct": distance,
            "buy_aggressor_usd": buy,
            "sell_aggressor_usd": sell,
            "net_aggressor_usd": buy - sell,
            "activity_notional_usd": total,
            "buy_aggressor_share_pct": buy / total * 100 if total else None,
            "oi_change_pct": oi_change_pct,
            "iv_change": iv_change,
            "signal": signal,
            "evidence_quality": quality,
            "rank_score": round(rank_score, 4),
            "history_samples": len(samples),
        })
    return sorted(
        ranked,
        key=lambda row: (row["rank_score"], row["activity_notional_usd"]),
        reverse=True,
    )[:max(0, int(limit))]

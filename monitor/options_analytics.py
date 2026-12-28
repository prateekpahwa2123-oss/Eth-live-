"""Transparent option-chain analytics calculated from currently tracked OI."""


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

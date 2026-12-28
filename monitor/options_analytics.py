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

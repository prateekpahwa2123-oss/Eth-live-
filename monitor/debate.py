"""Deterministic cross-examination layer for independent specialist evidence.

This is a transparent rule-based reviewer, not a claim of autonomous LLM debate.
"""
from itertools import combinations


INDEPENDENT_DOMAINS = {
    "Technical analysis", "Liquidity intelligence", "Futures & leverage", "Spot & macro"
}
SPECIALIST_NAMES = INDEPENDENT_DOMAINS | {
    "Options positioning", "Trade flow", "Volatility", "Liquidation intelligence"
}


def review_specialists(reports):
    by_name = {r.get("agent"): r for r in reports}
    usable_specialists = [by_name[name] for name in SPECIALIST_NAMES
                          if name in by_name and by_name[name].get("status") == "PARTIAL"]
    usable = [report for report in usable_specialists if report.get("agent") in INDEPENDENT_DOMAINS]
    challenges = []
    for left, right in combinations(usable_specialists, 2):
        a, b = float(left.get("score") or 0), float(right.get("score") or 0)
        if a >= 0.25 and b <= -0.25 or a <= -0.25 and b >= 0.25:
            challenges.append({
                "challenger": left["agent"],
                "challenged": right["agent"],
                "reason": "Specialist evidence points in opposite directions; the controller must retain the disagreement.",
                "scores": {left["agent"]: a, right["agent"]: b},
                "resolution": "UNRESOLVED — retain both views; controller must not force directional consensus.",
            })
    if len(usable) < 2:
        status = "PENDING"
        bias = "INSUFFICIENT INDEPENDENT EVIDENCE"
        score = 0.0
    elif challenges:
        status = "CONFLICT"
        bias = "CONFLICTS DETECTED"
        score = 0.0
    else:
        status = "PARTIAL"
        bias = "NO MATERIAL CROSS-DOMAIN CONFLICT DETECTED"
        score = sum(float(x.get("score") or 0) for x in usable) / len(usable)
    evidence = [f"Specialists with usable evidence: {len(usable_specialists)}",
                f"Independent market domains with usable evidence: {len(usable)}"]
    evidence.append(f"Cross-domain conflicts detected: {len(challenges)}")
    evidence.extend(
        f"{x['challenger']} challenges {x['challenged']}: {x['resolution']}"
        for x in challenges
    )
    limitations = []
    if len(usable) < 2:
        limitations.append("At least two independent non-options feeds are required for meaningful review.")
    limitations.extend([
        "This reviewer applies deterministic conflict rules; it is not a separate language-model agent.",
        "No historical forecast calibration or false-breakout outcome database is connected."
    ])
    return {
        "report": {
            "agent": "Independent risk & verification",
            "status": status,
            "bias": bias,
            "score": round(score, 3),
            "evidence": evidence,
            "limitations": limitations,
        },
        "challenges": challenges,
        "independent_domains_reviewed": [x["agent"] for x in usable],
        "specialists_reviewed": [x["agent"] for x in usable_specialists],
    }

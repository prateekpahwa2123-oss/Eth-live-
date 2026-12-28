"""Expiry-aware Deribit option instrument selection without network dependencies."""
from datetime import datetime, timezone, timedelta

from .config import MAX_EXPIRIES


def is_monthly_expiry(expiration_timestamp):
    """Deribit monthly ETH options expire on the last Friday of the month."""
    try:
        expiry = datetime.fromtimestamp(float(expiration_timestamp) / 1000, timezone.utc).date()
    except (TypeError, ValueError, OSError, OverflowError):
        return False
    if expiry.weekday() != 4:
        return False
    last_day = (expiry.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    while last_day.weekday() != 4:
        last_day -= timedelta(days=1)
    return expiry == last_day


def choose_instruments(instruments, max_expiries=MAX_EXPIRIES):
    """Choose nearest active expiries plus the nearest monthly expiry."""
    valid = [
        item for item in instruments or []
        if isinstance(item, dict) and item.get("is_active") and item.get("instrument_name")
    ]
    expiries = sorted({
        item.get("expiration_timestamp")
        for item in valid if item.get("expiration_timestamp")
    })
    chosen = set(expiries[:max_expiries])
    monthly = [expiry for expiry in expiries if is_monthly_expiry(expiry)]
    if monthly:
        chosen.add(monthly[0])
    return [item for item in valid if item.get("expiration_timestamp") in chosen]

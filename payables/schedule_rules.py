"""Scheduled dispatch windows apply to the provider-resolved date, not the printed due date."""

from .calendar import SP


def in_slot(now, settlement, noon=False):
    if now.utcoffset() is None:
        return False
    local = now.astimezone(SP)
    return local.date() == settlement and (local.hour, local.minute) == (
        12 if noon else 8,
        0,
    )


def eligible_retry(p, now, outcome):
    return (
        outcome == "PROVIDER_INTERNAL_ERROR"
        and p["scheduled"]
        and not p["is_noon_retry"]
        and p["attempted_at_sp"] is not None
        and in_slot(p["attempted_at_sp"], p["settlement"])
        and p["attempted_at_sp"] <= now
        and now.astimezone(SP).date() == p["settlement"]
        and now.astimezone(SP).hour < 12
        and not (p.get("batch") or {}).get("authorization_invalidated_at_sp")
    )

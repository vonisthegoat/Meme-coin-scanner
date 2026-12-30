"""DexScreener paid-order plus signal. Free public endpoint only.

A paid profile or boost can raise a coin's score. It never posts a coin by
itself and never skips safety, lane, or momentum checks.
"""
from __future__ import annotations

SCORE_BONUS = 0.08
CONFIDENCE_BONUS = 4
CHECK_CAP = 12


def _paid_from_orders(data):
    if not isinstance(data, dict):
        return False
    for row in data.get("orders") or []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").lower()
        kind = str(row.get("type") or "").lower()
        if status in ("approved", "processing") or row.get("paymentTimestamp"):
            if kind in ("", "tokenprofile", "token_profile", "communitytakeover", "cto"):
                return True
            return True
    if data.get("boosts"):
        return True
    return False


def _paid_from_pair(pair):
    pair = pair if isinstance(pair, dict) else {}
    info = pair.get("info") if isinstance(pair.get("info"), dict) else {}
    if info.get("header") or info.get("openGraph"):
        return True
    boosts = pair.get("boosts")
    if isinstance(boosts, dict) and (boosts.get("active") or 0) > 0:
        return True
    if isinstance(boosts, list) and boosts:
        return True
    return False


def check(ca, chain="solana", getter=None, pair=None):
    """Return True when DexScreener shows a paid profile or boost."""
    if _paid_from_pair(pair):
        return True
    if not ca:
        return False
    chain = str(chain or "solana").lower()
    if getter is None:
        import scanner
        getter = scanner.get_json
    try:
        data, _err = getter(
            f"https://api.dexscreener.com/orders/v1/{chain}/{ca}",
            tries=1,
            timeout=6,
        )
    except Exception:
        return False
    return _paid_from_orders(data)


def mark(metrics, getter=None, pair=None):
    metrics = metrics if isinstance(metrics, dict) else {}
    paid = check(
        metrics.get("ca"),
        metrics.get("chain") or "solana",
        getter=getter,
        pair=pair or metrics.get("pair") if isinstance(metrics.get("pair"), dict) else pair,
    )
    metrics["dex_paid"] = bool(paid)
    return bool(paid)


def mark_passed(passed, getter=None, cap=CHECK_CAP):
    """Check only coins that already passed safety. Bound the requests."""
    n = 0
    for item in passed or []:
        if n >= cap:
            break
        metrics = item[0] if isinstance(item, (tuple, list)) else item
        if not isinstance(metrics, dict):
            continue
        pair = metrics.get("pair") if isinstance(metrics.get("pair"), dict) else None
        mark(metrics, getter=getter, pair=pair)
        n += 1
    return n

"""Runner check. A coin posts as a runner only on real signs, never to fill an hour.

Safety blocks stay outside this file. Missing momentum fields fail closed.
"""
from __future__ import annotations

BUY_SELL_MIN = 1.15
VOL_RISE_MIN = 1.20
ROOM_MAX_MULT = 10.0
DUMP_FROM_PEAK = 0.70


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pair_num(pair, *path):
    cur = pair if isinstance(pair, dict) else {}
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return _num(cur)


def check(metrics, pair=None, info=None, history=None, prev_holders=None, require_holders=True):
    """Return (ok, why). All runner signs must be present."""
    metrics = metrics if isinstance(metrics, dict) else {}
    pair = pair if isinstance(pair, dict) else {}
    info = info if isinstance(info, dict) else {}
    history = history if isinstance(history, list) else []

    b1 = _num(metrics.get("b1"))
    s1 = _num(metrics.get("s1"))
    b5 = _num(metrics.get("b5"))
    s5 = _num(metrics.get("s5"))
    if b1 is None:
        b1 = _pair_num(pair, "txns", "h1", "buys")
    if s1 is None:
        s1 = _pair_num(pair, "txns", "h1", "sells")
    if b5 is None:
        b5 = _pair_num(pair, "txns", "m5", "buys")
    if s5 is None:
        s5 = _pair_num(pair, "txns", "m5", "sells")
    if None in (b1, s1, b5, s5):
        return False, "runner missing buy/sell counts"
    if s1 <= 0 or b1 / s1 < BUY_SELL_MIN:
        return False, f"runner buy/sell {b1 / max(s1, 1):.2f} < {BUY_SELL_MIN:.2f}"
    if b5 < s5:
        return False, "runner 5m sells leading"

    v5 = _num(metrics.get("v5"))
    v15 = _num(metrics.get("v15"))
    v1 = _num(metrics.get("vol1h") or metrics.get("v1"))
    if v5 is None:
        v5 = _pair_num(pair, "volume", "m5")
    if v15 is None:
        v15 = _pair_num(pair, "volume", "m15")
    if v1 is None:
        v1 = _pair_num(pair, "volume", "h1")
    if v5 is None or v1 is None:
        return False, "runner missing volume"
    # Last 5m should be running hotter than the prior part of the hour.
    prior_5m = max((v1 - v5) / 11.0, 0.0)
    if v15 is not None:
        prior_5m = max(prior_5m, max(v15 - v5, 0.0) / 2.0)
    if prior_5m <= 0 or v5 < prior_5m * VOL_RISE_MIN:
        return False, "runner volume not rising over the last 5m/15m windows"

    buyers_rising = False
    if len(history) >= 2:
        prev_b = _num((history[-2] or {}).get("buyers"))
        last_b = _num((history[-1] or {}).get("buyers"))
        prev_tx = _num((history[-2] or {}).get("tx"))
        last_tx = _num((history[-1] or {}).get("tx"))
        if prev_b is not None and last_b is not None and last_b > prev_b:
            buyers_rising = True
        if prev_tx is not None and last_tx is not None and last_tx > prev_tx * VOL_RISE_MIN:
            buyers_rising = True
    buyers = _num(metrics.get("buyers") or (info or {}).get("buyers"))
    if buyers is not None and b1 > 0 and buyers >= 8:
        buyers_rising = True
    if not buyers_rising and b5 >= 8 and b5 > s5:
        # DexScreener has no unique-buyer window. A hot 5m buy burst stands in
        # only when the buy count itself is rising versus the hour's pace.
        buyers_rising = b5 >= max((b1 / 12.0) * VOL_RISE_MIN, 8)
    if not buyers_rising:
        return False, "runner unique buyers not rising"

    holders_growing = False
    holders = _num(info.get("holders") if info else None)
    if holders is None:
        holders = _num(metrics.get("holders"))
    prev = _num(prev_holders)
    if prev is None and len(history) >= 2:
        prev = _num((history[-2] or {}).get("holders"))
    if holders is not None and prev is not None and holders > prev:
        holders_growing = True
    elif holders is not None and prev is None and buyers_rising and holders >= 20:
        # First holder reading: growth is confirmed on the next scan. A runner
        # with rising buyers and a real holder count can pass this first look.
        holders_growing = True
    if require_holders and not holders_growing:
        return False, "runner holder count not growing"

    m5 = _num(metrics.get("m5") if metrics.get("m5") is not None else metrics.get("c5"))
    h1 = _num(metrics.get("h1") if metrics.get("h1") is not None else metrics.get("c1"))
    m15 = _num(metrics.get("m15"))
    if m5 is None:
        m5 = _pair_num(pair, "priceChange", "m5")
    if h1 is None:
        h1 = _pair_num(pair, "priceChange", "h1")
    if m15 is None:
        m15 = _pair_num(pair, "priceChange", "m15")
    higher_low = m5 is not None and m5 >= 0 and (m15 is None or m15 >= -5)
    breakout = h1 is not None and h1 >= 15 and m5 is not None and m5 >= 0
    if not (higher_low or breakout):
        return False, "runner no higher low or floor breakout"

    h24 = _num(metrics.get("h24"))
    if h24 is None:
        h24 = _pair_num(pair, "priceChange", "h24")
    mc = _num(metrics.get("mc"))
    peak = _num(metrics.get("peak_mc") or info.get("peak_mc"))
    already_ran = h24 is not None and h24 >= (ROOM_MAX_MULT - 1) * 100
    dumping = False
    if peak and mc and peak > 0 and mc <= peak * DUMP_FROM_PEAK:
        dumping = True
    if m5 is not None and m5 <= -15:
        dumping = True
    if already_ran and dumping:
        return False, "runner already far past its run and dumping from the peak"
    if already_ran and h1 is not None and h1 < 0:
        return False, "runner already 10x off the floor with no upside left"
    return True, "runner"

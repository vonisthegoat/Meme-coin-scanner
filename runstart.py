"""Run-start check. Catch the beginning of a real run at any market cap or age.

Safety stays outside this file. Soft filters such as age, MC caps, and tweets
do not belong here.
"""
from __future__ import annotations

VOL_SURGE = 2.0
H6_MAX_MULT = 3.0
DUMP_FROM_HIGH = 0.15
WASH_VOL_LIQ = 15.0


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def hourly_average(pair, metrics=None):
    pair = pair if isinstance(pair, dict) else {}
    metrics = metrics if isinstance(metrics, dict) else {}
    vol = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    h6 = _num(vol.get("h6") if vol.get("h6") is not None else metrics.get("v6"))
    h24 = _num(vol.get("h24") if vol.get("h24") is not None else metrics.get("v24"))
    h1 = _num(vol.get("h1") if vol.get("h1") is not None else metrics.get("v1") or metrics.get("vol1h"))
    avgs = []
    if h6 and h6 > 0:
        avgs.append(h6 / 6.0)
    if h24 and h24 > 0:
        avgs.append(h24 / 24.0)
    if not avgs and h1 and h1 > 0:
        avgs.append(h1)
    return min(avgs) if avgs else None


def check(metrics, pair=None, state=None):
    """Return (ok, why). Missing run-start fields fail closed."""
    metrics = metrics if isinstance(metrics, dict) else {}
    pair = pair if isinstance(pair, dict) else {}
    vol = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    pc = pair.get("priceChange") if isinstance(pair.get("priceChange"), dict) else {}
    tx = pair.get("txns") if isinstance(pair.get("txns"), dict) else {}

    v1 = _num(metrics.get("v1") or metrics.get("vol1h") or vol.get("h1"))
    v5 = _num(metrics.get("v5") if metrics.get("v5") is not None else vol.get("m5"))
    avg = hourly_average(pair, metrics)
    if v5 is None or avg is None or avg <= 0:
        return False, "run start missing volume"
    pace = max(v1 or 0.0, v5 * 12.0)
    if pace < avg * VOL_SURGE:
        return False, f"run start volume pace ${pace:,.0f} < {VOL_SURGE:.0f}x avg ${avg:,.0f}"

    b1 = _num(metrics.get("b1") if metrics.get("b1") is not None else (tx.get("h1") or {}).get("buys"))
    s1 = _num(metrics.get("s1") if metrics.get("s1") is not None else (tx.get("h1") or {}).get("sells"))
    b5 = _num(metrics.get("b5") if metrics.get("b5") is not None else (tx.get("m5") or {}).get("buys"))
    s5 = _num(metrics.get("s5") if metrics.get("s5") is not None else (tx.get("m5") or {}).get("sells"))
    if b1 is None or s1 is None:
        return False, "run start missing buys/sells"
    if b1 <= s1:
        return False, "run start buys not leading sells"
    if b5 is not None and s5 is not None and b5 <= s5:
        return False, "run start 5m buys not leading sells"

    h6 = _num(metrics.get("h6") if metrics.get("h6") is not None else pc.get("h6"))
    if h6 is not None and h6 > (H6_MAX_MULT - 1.0) * 100.0:
        return False, f"run start already up {h6:.0f}% in 6h"

    m5 = _num(metrics.get("m5") if metrics.get("m5") is not None else metrics.get("c5"))
    if m5 is None:
        m5 = _num(pc.get("m5"))
    m15 = _num(metrics.get("m15") if metrics.get("m15") is not None else pc.get("m15"))
    h1 = _num(metrics.get("h1") if metrics.get("h1") is not None else metrics.get("c1"))
    if h1 is None:
        h1 = _num(pc.get("h1"))
    if m5 is None or m5 < 0:
        return False, "run start 5m is not holding"
    higher_lows = m15 is None or m15 >= 0 or (h1 is not None and h1 >= 0)
    mc = _num(metrics.get("mc") or pair.get("marketCap") or pair.get("fdv"))
    high = mc
    if isinstance(state, dict) and metrics.get("ca"):
        row = (state.get("mc_highs") or {}).get(metrics.get("ca"))
        if isinstance(row, dict) and _num(row.get("high")):
            high = max(high or 0, _num(row.get("high")))
    if mc and high and mc < high * (1.0 - DUMP_FROM_HIGH):
        return False, "run start dumping from the peak"
    broke = bool(mc and high and mc >= high * 0.995 and (h1 or 0) > 0)
    if not (higher_lows or broke):
        return False, "run start no range break or higher lows"

    liq = _num(metrics.get("liq") or ((pair.get("liquidity") or {}).get("usd") if isinstance(pair.get("liquidity"), dict) else None))
    if liq and v1 and v1 > WASH_VOL_LIQ * liq:
        return False, "run start wash volume hint"
    return True, "run start"

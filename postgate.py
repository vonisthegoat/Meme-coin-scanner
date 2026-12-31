"""Last-second momentum gate and the untweeted SLR profile.

Every Telegram coin post runs through confirm() right before send.
Untweeted coins, and every coin while X is unreadable, must also match
the SLR profile. Safety checks stay outside this file.
"""
from __future__ import annotations

import os
import time

# Untweeted / X-unreadable coins must match the SELORA/SLR profile.
UNTWEETED_MC_MIN = 25_000
UNTWEETED_MC_MAX = 60_000
UNTWEETED_MAX_AGE_MIN = 60.0
UNTWEETED_LIQ_MIN = 15_000
# Social stays recorded, but a missing link no longer blocks a coin that
# already fits the rest of the early shape. Several SOL Early skips later ran.
UNTWEETED_REQUIRE_SOCIAL = False
UNTWEETED_M5_MIN = 0.0          # 5m change must be positive (strictly above 0)
UNTWEETED_V5_MIN = 1_500.0      # active 5m volume, USD

# Last-second gate, every lane and source.
GATE_M5_MIN = 0.0               # 5m price change >= 0
GATE_V5_MIN = 1_500.0
GATE_V5_COLLAPSE_RATIO = 0.50   # 5m volume vs previous 5m / h1 average
GATE_MAX_OFF_HIGH = 0.15        # current MC no more than 15% below recent high
GATE_RECHECK_WAIT_SEC = 35.0    # stay inside 30-45s
GATE_HOLD_SLACK = 0.0           # re-check: price and MC holding or rising
GATE_MAX_WAITS_PER_RUN = 3
HIGH_KEEP_SEC = 2 * 3600

_WAITS = 0


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def reset_waits():
    global _WAITS
    _WAITS = 0


def wait_seconds():
    raw = os.environ.get("POSTGATE_WAIT_SEC")
    if raw is None or raw == "":
        return float(GATE_RECHECK_WAIT_SEC)
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return float(GATE_RECHECK_WAIT_SEC)


def has_real_social(metrics=None, pair=None, extra=None):
    """True when DexScreener, metrics, or pump.fun metadata has X, Telegram, or a website."""
    metrics = metrics if isinstance(metrics, dict) else {}
    pair = pair if isinstance(pair, dict) else {}
    extra = extra if isinstance(extra, dict) else {}
    socials = metrics.get("socials") if isinstance(metrics.get("socials"), dict) else {}
    if socials.get("twitter") or socials.get("telegram") or socials.get("website"):
        return True
    if metrics.get("has_social"):
        return True
    links = metrics.get("social_links") or []
    if links:
        return True
    info = pair.get("info") if isinstance(pair.get("info"), dict) else {}
    for row in info.get("socials") or []:
        if isinstance(row, dict) and row.get("url"):
            kind = str(row.get("type") or "").lower()
            url = str(row.get("url") or "").lower()
            if kind in ("twitter", "telegram", "website") or "x.com/" in url or "twitter.com/" in url or "t.me/" in url:
                return True
    if info.get("websites"):
        return True
    for key in ("twitter", "telegram", "website"):
        if extra.get(key) or pair.get(key):
            return True
    return False


def _pair_fields(pair):
    pair = pair if isinstance(pair, dict) else {}
    pc = pair.get("priceChange") if isinstance(pair.get("priceChange"), dict) else {}
    vol = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    tx = pair.get("txns") if isinstance(pair.get("txns"), dict) else {}
    m5tx = tx.get("m5") if isinstance(tx.get("m5"), dict) else {}
    created = pair.get("pairCreatedAt")
    age_min = None
    if isinstance(created, (int, float)) and not isinstance(created, bool) and created:
        created_s = created / 1000.0 if created > 10_000_000_000 else float(created)
        age_min = (time.time() - created_s) / 60.0
    liq = None
    if isinstance(pair.get("liquidity"), dict):
        liq = _num(pair["liquidity"].get("usd"))
    return {
        "mc": _num(pair.get("marketCap") or pair.get("fdv")),
        "liq": liq,
        "age_min": age_min,
        "price": _num(pair.get("priceUsd")),
        "m5": _num(pc.get("m5")),
        "m15": _num(pc.get("m15")),
        "h1": _num(pc.get("h1")),
        "v5": _num(vol.get("m5")),
        "v15": _num(vol.get("m15")),
        "v1": _num(vol.get("h1")),
        "b5": _num(m5tx.get("buys")),
        "s5": _num(m5tx.get("sells")),
        "pair": pair,
    }


def _metric_fields(metrics, pair=None):
    metrics = metrics if isinstance(metrics, dict) else {}
    fields = _pair_fields(pair) if pair else {}
    out = dict(fields)
    for key, aliases in (
        ("mc", ("mc",)),
        ("liq", ("liq", "liquidity")),
        ("age_min", ("age_min",)),
        ("price", ("price",)),
        ("m5", ("c5", "m5")),
        ("v5", ("v5",)),
        ("v1", ("v1", "vol1h")),
        ("b5", ("b5",)),
        ("s5", ("s5",)),
        ("m15", ("m15",)),
        ("h1", ("c1", "h1")),
    ):
        if out.get(key) is not None:
            continue
        for alias in aliases:
            val = _num(metrics.get(alias))
            if val is not None:
                out[key] = val
                break
    return out


def slr_profile(metrics, pair=None, extra_social=None):
    """Return (ok, why). why is always prefixed with not_slr_profile on failure."""
    fields = _metric_fields(metrics, pair)
    mc = fields.get("mc")
    liq = fields.get("liq")
    age = fields.get("age_min")
    m5 = fields.get("m5")
    b5 = fields.get("b5")
    s5 = fields.get("s5")
    v5 = fields.get("v5")
    missing = [name for name, val in (
        ("mc", mc), ("liq", liq), ("age", age), ("m5", m5), ("b5", b5), ("s5", s5), ("v5", v5),
    ) if val is None]
    if missing:
        return False, "not_slr_profile missing " + ", ".join(missing)
    if mc < UNTWEETED_MC_MIN or mc > UNTWEETED_MC_MAX:
        return False, f"not_slr_profile MC ${mc:,.0f} outside ${UNTWEETED_MC_MIN:,.0f}-${UNTWEETED_MC_MAX:,.0f}"
    if age >= UNTWEETED_MAX_AGE_MIN:
        return False, f"not_slr_profile age {age:.0f}m >= {UNTWEETED_MAX_AGE_MIN:.0f}m"
    if UNTWEETED_REQUIRE_SOCIAL and not has_real_social(metrics, pair, extra_social):
        return False, "not_slr_profile no real social"
    if liq < UNTWEETED_LIQ_MIN:
        return False, f"not_slr_profile liq ${liq:,.0f} < ${UNTWEETED_LIQ_MIN:,.0f}"
    if m5 <= UNTWEETED_M5_MIN:
        return False, f"not_slr_profile 5m change {m5:+.1f}% is not positive"
    if b5 <= s5:
        return False, f"not_slr_profile 5m buys {b5:.0f} <= sells {s5:.0f}"
    if v5 < UNTWEETED_V5_MIN:
        return False, f"not_slr_profile 5m volume ${v5:,.0f} < ${UNTWEETED_V5_MIN:,.0f}"
    return True, "slr profile"


def tied_to_real_tweet(metrics, matched=None):
    """True only when a verified tweet or catalyst is actually attached."""
    import narratives
    metrics = metrics if isinstance(metrics, dict) else {}
    if metrics.get("x_watch") or str(metrics.get("source") or "").startswith("x_watch"):
        return bool(metrics.get("tweet_url"))
    if narratives.x_data_unavailable():
        return False
    if narratives.tweet_reason_ok(metrics):
        return True
    if isinstance(matched, dict) and matched.get("verified"):
        return True
    if metrics.get("narrative_verified"):
        return True
    if narratives.elon_trump_reason(metrics) and (
        metrics.get("tweet_url") or metrics.get("catalyst_id") or metrics.get("lane") == "elon_trump"
    ):
        return True
    return False


def note_high(state, ca, mc, now=None):
    if not isinstance(state, dict) or not ca:
        return
    mc = _num(mc)
    if mc is None or mc <= 0:
        return
    now = time.time() if now is None else now
    book = state.setdefault("mc_highs", {})
    if not isinstance(book, dict):
        state["mc_highs"] = book = {}
    row = book.get(ca) if isinstance(book.get(ca), dict) else {}
    high = _num(row.get("high")) or 0
    book[ca] = {"high": max(high, mc), "ts": now}
    stale = [key for key, item in book.items()
             if not isinstance(item, dict) or now - (_num(item.get("ts")) or 0) > HIGH_KEEP_SEC]
    for key in stale[:80]:
        book.pop(key, None)


def recent_high(state, ca, fields):
    highs = []
    mc = _num((fields or {}).get("mc"))
    if mc:
        highs.append(mc)
    if isinstance(state, dict) and ca:
        row = (state.get("mc_highs") or {}).get(ca)
        if isinstance(row, dict):
            val = _num(row.get("high"))
            if val:
                highs.append(val)
        peaks = state.get("peak_mc") if isinstance(state.get("peak_mc"), dict) else {}
        peak_row = peaks.get(ca) if isinstance(peaks, dict) else None
        if isinstance(peak_row, dict):
            val = _num(peak_row.get("mc") or peak_row.get("peak"))
            if val:
                highs.append(val)
        elif _num(peak_row):
            highs.append(_num(peak_row))
    if mc:
        for key in ("m5", "m15", "h1"):
            change = _num((fields or {}).get(key))
            if change is None or change >= 0 or change <= -99:
                continue
            implied = mc / (1.0 + change / 100.0)
            if implied > 0:
                highs.append(implied)
    return max(highs) if highs else None


def _volume_baseline(fields):
    v5 = _num(fields.get("v5"))
    v15 = _num(fields.get("v15"))
    v1 = _num(fields.get("v1"))
    prev = None
    if v15 is not None and v5 is not None and v15 > v5:
        prev = (v15 - v5) / 2.0
    h1_avg = (v1 / 12.0) if v1 is not None and v1 > 0 else None
    vals = [item for item in (prev, h1_avg) if item is not None and item > 0]
    return max(vals) if vals else None


def momentum_ok(fields, state=None, ca=""):
    """First fresh snapshot. Returns (ok, why). Failures are fading."""
    m5 = fields.get("m5")
    b5 = fields.get("b5")
    s5 = fields.get("s5")
    v5 = fields.get("v5")
    mc = fields.get("mc")
    missing = [name for name, val in (("m5", m5), ("b5", b5), ("s5", s5), ("v5", v5), ("mc", mc)) if val is None]
    if missing:
        return False, "fading missing " + ", ".join(missing)
    if m5 < GATE_M5_MIN:
        return False, f"fading 5m change {m5:+.1f}% < {GATE_M5_MIN:.0f}"
    if b5 <= s5:
        return False, f"fading 5m buys {b5:.0f} <= sells {s5:.0f}"
    if v5 < GATE_V5_MIN:
        return False, f"fading 5m volume ${v5:,.0f} < ${GATE_V5_MIN:,.0f}"
    baseline = _volume_baseline(fields)
    if baseline is not None and v5 < baseline * GATE_V5_COLLAPSE_RATIO:
        return False, f"fading 5m volume ${v5:,.0f} collapsing vs ${baseline:,.0f}"
    high = recent_high(state, ca, fields)
    if high and mc < high * (1.0 - GATE_MAX_OFF_HIGH):
        return False, f"fading MC ${mc:,.0f} is more than {GATE_MAX_OFF_HIGH:.0%} below high ${high:,.0f}"
    return True, "momentum holding"


def hold_ok(first, second):
    """Re-check: price and MC holding or rising, buys still lead."""
    if second.get("b5") is None or second.get("s5") is None:
        return False, "fading recheck missing buys/sells"
    if second["b5"] <= second["s5"]:
        return False, f"fading recheck buys {second['b5']:.0f} <= sells {second['s5']:.0f}"
    p1, p2 = first.get("price"), second.get("price")
    m1, m2 = first.get("mc"), second.get("mc")
    if p1 and p2 and p2 < p1 * (1.0 - GATE_HOLD_SLACK):
        return False, "fading recheck price fell"
    if m1 and m2 and m2 < m1 * (1.0 - GATE_HOLD_SLACK):
        return False, "fading recheck MC fell"
    if second.get("m5") is not None and second["m5"] < GATE_M5_MIN:
        return False, f"fading recheck 5m change {second['m5']:+.1f}%"
    return True, "held"


def fetch_pair(ca, chain="solana", getter=None):
    chain = str(chain or "solana").lower()
    if getter is None:
        import scanner
        getter = scanner.get_json
    data, _err = getter(f"https://api.dexscreener.com/tokens/v1/{chain}/{ca}")
    if not isinstance(data, list) or not data:
        return None
    best = None
    best_liq = -1
    for pair in data:
        if not isinstance(pair, dict):
            continue
        liq = 0
        if isinstance(pair.get("liquidity"), dict):
            liq = _num(pair["liquidity"].get("usd")) or 0
        if best is None or liq > best_liq:
            best, best_liq = pair, liq
    return best


def pump_socials(ca, getter=None):
    """Free pump.fun metadata. Missing or blocked stays empty."""
    if not ca:
        return {}
    if getter is None:
        import scanner
        getter = scanner.get_json
    try:
        data, _err = getter(f"https://frontend-api-v3.pump.fun/coins/{ca}", tries=1, timeout=6)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        "twitter": data.get("twitter") or "",
        "telegram": data.get("telegram") or "",
        "website": data.get("website") or "",
    }


def confirm(state, metrics, info=None, pair=None, getter=None, sleeper=None, deadline=None):
    """Fresh DexScreener check, wait, re-fetch. Returns (ok, why, pair)."""
    global _WAITS
    metrics = metrics if isinstance(metrics, dict) else {}
    ca = metrics.get("ca") or ""
    chain = metrics.get("chain") or "solana"
    sleeper = time.sleep if sleeper is None else sleeper
    live = fetch_pair(ca, chain, getter=getter) if ca else None
    if not live:
        return False, "fading no fresh DexScreener pair", pair
    fields = _pair_fields(live)
    note_high(state, ca, fields.get("mc"))
    extra = None
    if not has_real_social(metrics, live):
        extra = pump_socials(ca, getter=getter)
        if extra.get("twitter") or extra.get("telegram") or extra.get("website"):
            metrics["has_social"] = True
    lane = str(metrics.get("lane") or metrics.get("source") or "")
    if lane in ("early", "sol_early_trending") and not tied_to_real_tweet(metrics):
        ok, why = slr_profile(metrics, live, extra)
        if not ok:
            return False, why, live
    elif lane not in ("early", "sol_early_trending") and not tied_to_real_tweet(metrics):
        import runstart
        ok, why = runstart.check(metrics, live, state)
        if not ok:
            return False, why, live
    ok, why = momentum_ok(fields, state, ca)
    if not ok:
        return False, why if why.startswith("fading") else "fading " + why, live
    wait = wait_seconds()
    if wait > 0:
        if _WAITS >= GATE_MAX_WAITS_PER_RUN:
            return False, "fading recheck budget", live
        if deadline is not None and time.time() + wait + 8 > deadline:
            return False, "fading time budget", live
        try:
            import scanner
            if scanner.over_budget() and wait > 0 and (time.time() - scanner.T0) > scanner.RUN_BUDGET_SECONDS + 90:
                return False, "fading time budget", live
        except Exception:
            pass
        _WAITS += 1
        sleeper(wait)
        live2 = fetch_pair(ca, chain, getter=getter)
        if not live2:
            return False, "fading recheck DexScreener miss", live
        fields2 = _pair_fields(live2)
        note_high(state, ca, fields2.get("mc"))
        ok, why = hold_ok(fields, fields2)
        if not ok:
            return False, why, live2
        live = live2
        fields = fields2
    # Keep the alert card on the fresh numbers.
    if fields.get("mc"):
        metrics["mc"] = fields["mc"]
    if fields.get("liq") is not None:
        metrics["liq"] = fields["liq"]
    if fields.get("price"):
        metrics["price"] = fields["price"]
    if fields.get("m5") is not None:
        metrics["m5"] = fields["m5"]
        metrics["c5"] = fields["m5"]
    return True, "ok", live


def mark_fading(state, ca, why):
    if not isinstance(state, dict) or not ca:
        return
    checked = state.setdefault("checked", {})
    if isinstance(checked, dict):
        checked.pop(ca, None)
    watch = state.setdefault("fading_watch", {})
    if not isinstance(watch, dict):
        state["fading_watch"] = watch = {}
    watch[ca] = {"ts": time.time(), "why": str(why or "fading")[:160]}
    if len(watch) > 80:
        oldest = sorted(watch.items(), key=lambda item: (item[1] or {}).get("ts") or 0)
        for key, _row in oldest[:20]:
            watch.pop(key, None)

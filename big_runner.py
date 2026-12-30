"""Big Runner lane. Established, clean coins breaking out. Free APIs only.

This lane is separate from the early lane. It overrides the $100K no-catalyst
cap and the untweeted SLR profile. Safety still fails closed.
"""
from __future__ import annotations

import time

import decisionlog
import postgate
import source_scorecard

LANE = "big_runner"
LANE_TAG = "Big Runner"
SOURCE = "big_runner"

BIG_RUNNER_HOLDERS_MIN = 2_000
BIG_RUNNER_HOLDERS_FLOOR = 200
BIG_RUNNER_LIQ_MIN = 75_000
BIG_RUNNER_LIQ_FLOOR = 15_000
BIG_RUNNER_LIQ_MC_PCT = 0.05
BIG_RUNNER_TOP10_MAX = 25.0
BIG_RUNNER_INSIDER_MAX_PCT = 15.0
BIG_RUNNER_VOL_SURGE = 2.0
BIG_RUNNER_H6_MAX_MULT = 3.0          # not already up more than about 3x in 6h
BIG_RUNNER_WASH_VOL_LIQ = 15.0        # 1h volume vs liquidity
BIG_RUNNER_COOLDOWN_SEC = 24 * 3600
CANDIDATE_CAP = 40
SAFETY_CAP = 6
SEARCH_QUERIES = ("pumpswap", "pump", "raydium")


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def scaled_holders_min(mc):
    mc = _num(mc) or 0
    if mc >= 1_500_000:
        return BIG_RUNNER_HOLDERS_MIN
    return int(max(BIG_RUNNER_HOLDERS_FLOOR, min(BIG_RUNNER_HOLDERS_MIN, round(mc / 750.0))))


def scaled_liq_min(mc):
    mc = _num(mc) or 0
    return max(BIG_RUNNER_LIQ_FLOOR, min(BIG_RUNNER_LIQ_MIN, mc * BIG_RUNNER_LIQ_MC_PCT))


def limits(mc=None):
    liq_min = scaled_liq_min(mc) if mc else BIG_RUNNER_LIQ_FLOOR
    holders_min = scaled_holders_min(mc) if mc else BIG_RUNNER_HOLDERS_FLOOR
    return dict(
        mc_min=1, mc_max=50_000_000, liq_min=liq_min, liq_pct=0.02,
        age_min=0, age_max=0, vol_min=0, vol_liq_ratio=0.05, min_sells=10,
        h1_min=-5.0, buy_sell=1.0, m5_spike=80.0, drop_max=25.0,
        creator_max=3.0, insider_total=BIG_RUNNER_INSIDER_MAX_PCT,
        insider_one=BIG_RUNNER_INSIDER_MAX_PCT, top_wallet=5.0,
        top10=BIG_RUNNER_TOP10_MAX, lp_min=90.0, holders_min=holders_min,
        quotes=None,
    )


def safety_limits(mc=None):
    row = limits(mc)
    # Judge every insider graph as a % of supply, including large graphs.
    row["insider_include_large"] = True
    return row


def hourly_average(pair):
    vol = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    h6 = _num(vol.get("h6"))
    h24 = _num(vol.get("h24"))
    avgs = []
    if h6 and h6 > 0:
        avgs.append(h6 / 6.0)
    if h24 and h24 > 0:
        avgs.append(h24 / 24.0)
    return min(avgs) if avgs else None


def volume_surging(pair):
    vol = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    v1 = _num(vol.get("h1")) or 0.0
    v5 = _num(vol.get("m5")) or 0.0
    avg = hourly_average(pair)
    if not avg or avg <= 0:
        return False, "no hourly volume average"
    pace = max(v1, v5 * 12.0)
    if pace < avg * BIG_RUNNER_VOL_SURGE:
        return False, f"volume pace ${pace:,.0f} < {BIG_RUNNER_VOL_SURGE:.0f}x avg ${avg:,.0f}"
    return True, "volume surge"


def recent_high(state, ca, pair, metrics):
    highs = []
    mc = _num((metrics or {}).get("mc") or (pair or {}).get("marketCap") or (pair or {}).get("fdv"))
    if mc:
        highs.append(mc)
    book = (state or {}).get("mc_highs") if isinstance(state, dict) else None
    row = book.get(ca) if isinstance(book, dict) else None
    if isinstance(row, dict) and _num(row.get("high")):
        highs.append(_num(row.get("high")))
    pc = pair.get("priceChange") if isinstance(pair.get("priceChange"), dict) else {}
    if mc:
        for key in ("m5", "m15", "h1", "h6"):
            change = _num(pc.get(key))
            if change is None or change >= 0 or change <= -99:
                continue
            implied = mc / (1.0 + change / 100.0)
            if implied > 0:
                highs.append(implied)
    return max(highs) if highs else None


def breakout_ok(state, ca, pair, metrics):
    """Volume surge, buys lead, range break or higher lows, not already 3x in 6h."""
    import runstart
    return runstart.check(metrics, pair, state)


def eligible(metrics, pair, info=None):
    info = info if isinstance(info, dict) else {}
    mc = _num((metrics or {}).get("mc"))
    liq = _num((metrics or {}).get("liq"))
    need_liq = scaled_liq_min(mc)
    if liq is None or liq < need_liq:
        return False, f"liq ${liq or 0:,.0f} < ${need_liq:,.0f}"
    holders = info.get("holders")
    need_holders = scaled_holders_min(mc)
    if holders is not None and holders < need_holders:
        return False, f"holders {holders} < {need_holders}"
    top10 = info.get("top10")
    if isinstance(top10, (int, float)) and top10 > BIG_RUNNER_TOP10_MAX:
        return False, f"top 10 hold {top10:.1f}% > {BIG_RUNNER_TOP10_MAX:.0f}%"
    return True, "ok"


def cooldown_blocks(state, ca, mc, now=None):
    now = time.time() if now is None else now
    book = (state or {}).get("big_runner_posted") if isinstance(state, dict) else None
    row = book.get(ca) if isinstance(book, dict) else None
    if not isinstance(row, dict):
        return False, ""
    posted_ts = _num(row.get("ts")) or 0
    ath = _num(row.get("ath")) or 0
    if mc and ath and mc > ath:
        return False, ""
    if now - posted_ts < BIG_RUNNER_COOLDOWN_SEC:
        return True, "big runner cooldown"
    return False, ""


def mark_posted(state, ca, mc, now=None):
    now = time.time() if now is None else now
    book = state.setdefault("big_runner_posted", {})
    prev = book.get(ca) if isinstance(book.get(ca), dict) else {}
    ath = max(_num(prev.get("ath")) or 0, _num(mc) or 0)
    book[ca] = {"ts": now, "mc": mc, "ath": ath}


def _add(found, ca, pair=None):
    if not ca or ca in found:
        if ca and pair and not found.get(ca):
            found[ca] = pair
        return
    if len(found) >= CANDIDATE_CAP:
        return
    found[ca] = pair


def collect(scanner, state, deadline=None):
    found = {}

    def room():
        return deadline is None or time.time() < deadline

    for url in (
        "https://api.dexscreener.com/token-boosts/top/v1",
        "https://api.dexscreener.com/token-profiles/latest/v1",
    ):
        if not room():
            break
        data, _err = scanner.get_json(url, tries=1)
        rows = data if isinstance(data, list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("chainId") or "").lower() not in ("solana", ""):
                continue
            _add(found, scanner.normalize_ca(row.get("tokenAddress") or row.get("address")))
    if room():
        data, _err = scanner.get_json(
            "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1",
            tries=1,
            headers={"Accept": "application/json;version=20230302"},
        )
        pools = data.get("data") if isinstance(data, dict) else None
        for pool in pools or []:
            rel = (pool or {}).get("relationships") or {}
            base = ((rel.get("base_token") or {}).get("data") or {}).get("id") or ""
            mint = base.split("_", 1)[1] if "_" in base else ""
            _add(found, scanner.normalize_ca(mint))
    for query in SEARCH_QUERIES:
        if not room() or len(found) >= CANDIDATE_CAP:
            break
        data, _err = scanner.get_json(
            "https://api.dexscreener.com/latest/dex/search",
            params={"q": query},
            tries=1,
        )
        pairs = data.get("pairs") if isinstance(data, dict) else None
        for pair in pairs or []:
            if str(pair.get("chainId") or "").lower() != "solana":
                continue
            ca = scanner.normalize_ca((pair.get("baseToken") or {}).get("address"))
            _add(found, ca, pair)
    mentions = ((state or {}).get("source_scorecard") or {}).get("mentions") or []
    for row in mentions:
        if not isinstance(row, dict):
            continue
        _add(found, scanner.normalize_ca(row.get("ca")))
    return found


def _best_pair(pairs):
    best = None
    best_liq = -1
    for pair in pairs or []:
        if not isinstance(pair, dict) or str(pair.get("chainId") or "").lower() != "solana":
            continue
        liq = _num(((pair.get("liquidity") or {}).get("usd"))) or 0
        if best is None or liq > best_liq:
            best, best_liq = pair, liq
    return best


def run(state, scanner, token, chat_id, dry_run, deadline=None):
    log = getattr(scanner, "log", print)
    if source_scorecard.is_distrusted(state, SOURCE):
        log("Big Runner: source auto-distrusted")
        decisionlog.record(LANE, "", "", "skip", "source auto-distrusted")
        return {"checked": 0, "passed": 0, "posted": 0}
    found = collect(scanner, state, deadline)
    stats = {"checked": 0, "passed": 0, "posted": 0, "failed": 0}
    safety_used = 0
    for ca, pair in found.items():
        if deadline is not None and time.time() >= deadline:
            break
        if pair is None:
            data, _err = scanner.get_json(f"https://api.dexscreener.com/tokens/v1/solana/{ca}")
            pair = _best_pair(data if isinstance(data, list) else [])
        if not pair:
            continue
        stats["checked"] += 1
        mc_guess = _num(pair.get("marketCap") or pair.get("fdv"))
        ok, why, metrics = scanner.prefilter(ca, pair, limits(mc_guess))
        metrics["source"] = SOURCE
        metrics["lane"] = LANE
        metrics["lane_tag"] = LANE_TAG
        metrics["big_runner"] = True
        postgate.note_high(state, ca, metrics.get("mc"))
        if not ok:
            stats["failed"] += 1
            decisionlog.record(LANE, ca, metrics.get("sym"), "fail", why)
            continue
        elig, elig_why = eligible(metrics, pair)
        if not elig:
            stats["failed"] += 1
            decisionlog.record(LANE, ca, metrics.get("sym"), "fail", elig_why)
            continue
        br_ok, br_why = breakout_ok(state, ca, pair, metrics)
        if not br_ok:
            stats["failed"] += 1
            decisionlog.record(LANE, ca, metrics.get("sym"), "fail", br_why)
            continue
        blocked, cool_why = cooldown_blocks(state, ca, metrics.get("mc"))
        if blocked:
            decisionlog.record(LANE, ca, metrics.get("sym"), "skip", cool_why)
            continue
        if ca in (state.get("alerted") or {}) and cooldown_blocks(state, ca, metrics.get("mc"))[0]:
            decisionlog.record(LANE, ca, metrics.get("sym"), "skip", "already called")
            continue
        import brag_block
        if brag_block.blocked(state, ca):
            decisionlog.record(LANE, ca, metrics.get("sym"), "skip", "bragged_cas")
            continue
        if safety_used >= SAFETY_CAP:
            decisionlog.record(LANE, ca, metrics.get("sym"), "skip", "safety cap this run")
            continue
        safety_used += 1
        verdict, safe_why, info = scanner.safety_analyze(metrics, safety_limits(metrics.get("mc")))
        if verdict != "pass":
            stats["failed"] += 1
            decisionlog.record(LANE, ca, metrics.get("sym"), "fail", safe_why)
            continue
        elig, elig_why = eligible(metrics, pair, info)
        if not elig:
            stats["failed"] += 1
            decisionlog.record(LANE, ca, metrics.get("sym"), "fail", elig_why)
            continue
        # Keep the Big Runner tag even if the sold-down bundle exception fired.
        metrics["lane"] = LANE
        metrics["source"] = SOURCE
        metrics["lane_tag"] = LANE_TAG
        stats["passed"] += 1
        decisionlog.record(LANE, ca, metrics.get("sym"), "pass", "ok")
        if scanner.deliver_alert(state, token, chat_id, metrics, info):
            stats["posted"] += 1
            mark_posted(state, ca, metrics.get("mc"))
    log(
        f"Big Runner: checked {stats['checked']}, passed {stats['passed']}, "
        f"failed {stats['failed']}, posted {stats['posted']}"
    )
    return stats

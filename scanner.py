#!/usr/bin/env python3
"""Standalone Solana meme-coin scanner (no AI). Runs on GitHub Actions.

Each run: pull fresh candidates -> pre-filter on DexScreener/GeckoTerminal data
-> deep-check survivors on RugCheck -> post at most MAX_POSTS passing coins to Telegram.

Env vars:
  TELEGRAM_BOT_TOKEN  (GitHub Actions secret; never printed or written anywhere)
  TELEGRAM_CHAT_ID    default -1006049348166
  DRY_RUN             "1" = print the alert instead of posting (no Telegram call, alerts not remembered)
  X_BEARER_TOKEN      optional, unused for now (see x_hook())
  STATE_PATH          optional, default state.json next to this file
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import requests

import followups
import links

# ============================ THRESHOLDS (edit these) ============================
MC_MIN = 20_000              # market cap range, USD
MC_MAX = 1_500_000
LIQ_MIN = 20_000             # liquidity floor, USD
LIQ_MIN_PCT_OF_MC = 0.15     # liquidity must also be >= this share of market cap
AGE_MIN_MINUTES = 15         # pair must be at least this old
H1_CHANGE_MIN = 0.0          # 1h price change must be above this (%)
BUY_SELL_RATIO_MIN = 1.1     # 1h buys / sells (count)
M5_SPIKE_MAX = 50.0          # skip if up more than this % in 5 minutes
DROP_FROM_HIGH_MAX = 30.0    # skip if price is down this % or more vs 5m/15m/30m/1h ago

CREATOR_MAX_PCT = 3.0        # RugCheck: creator holding
INSIDER_TOTAL_MAX_PCT = 10.0 # all insider networks combined, % of supply
INSIDER_ONE_MAX_PCT = 10.0   # any single network
TOP_WALLET_MAX_PCT = 8.0     # biggest non-pool wallet
TOP10_MAX_PCT = 25.0         # top 10 non-pool wallets combined
LP_MIN_LOCKED_PCT = 90.0     # LP locked/burned, only enforced on non-PumpSwap AMMs
BUNDLE_TOP_N = 19            # how many top non-pool holders to look at
SAME_BALANCE_COUNT = 6       # 6+ holders within +-5% of each other = bundle
SAME_BALANCE_TOL = 0.05
DIST_BUNDLE_COUNT = 12       # 12+ holders in a narrow band...
DIST_BUNDLE_MAX_RATIO = 2.0  # ...largest <= 2x smallest...
DIST_BUNDLE_EACH_UNDER = 1.0 # ...each under this % of supply

MAX_CANDIDATES = 90          # coins pulled per run (batch calls are cheap; ~60 is the minimum useful)
MAX_DEEP_CHECKS = 12         # RugCheck deep checks per run
MAX_POSTS = 2                # alerts per run
BLOCKED_CACHE_MIN = 180      # don't re-check hard-blocked coins for this long
SOFT_CACHE_MIN = 30          # ...or soft-failed / passed-but-not-posted coins
PREFAIL_CACHE_MIN = 10       # ...or coins that failed the cheap pre-filter
ALERTED_KEEP_DAYS = 14
RUN_BUDGET_SECONDS = 170     # stop doing optional work after this
DEFAULT_CHAT_ID = "-1006049348166"
# =================================================================================

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get("STATE_PATH") or os.path.join(HERE, "state.json")
DRY_RUN = os.environ.get("DRY_RUN", "") == "1"
T0 = time.time()
SESSION = requests.Session()
SESSION.headers.update(UA)
STATS = {"http_calls": 0, "http_fail": 0}


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def over_budget():
    return time.time() - T0 > RUN_BUDGET_SECONDS


# ------------------------------------------------------------------ HTTP
def get_json(url, timeout=12, tries=3, params=None, headers=None):
    """GET with timeout, retry and backoff on 429/5xx. Returns (data, error_string)."""
    # NEVER call token-boosts/latest/v1 (it hangs).
    assert "token-boosts/latest" not in url
    err = None
    for i in range(tries):
        try:
            STATS["http_calls"] += 1
            r = SESSION.get(url, timeout=timeout, params=params, headers=headers)
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                wait = 1.5 * (2 ** i)
                ra = r.headers.get("Retry-After")
                if ra and ra.isdigit():
                    wait = min(max(wait, int(ra)), 15)
                if i < tries - 1 and not over_budget():
                    time.sleep(wait)
                    continue
                break
            if r.status_code != 200:
                err = f"HTTP {r.status_code}"
                break
            return r.json(), None
        except requests.RequestException as e:
            err = type(e).__name__
            if i < tries - 1:
                time.sleep(1.0 * (i + 1))
        except ValueError:
            err = "bad json"
            break
    STATS["http_fail"] += 1
    return None, err


# ------------------------------------------------------------------ state
def load_state():
    try:
        with open(STATE_PATH) as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    s.setdefault("alerted", {})
    s.setdefault("checked", {})
    return s


def save_state(s):
    now = time.time()
    s["alerted"] = {k: v for k, v in s["alerted"].items()
                    if now - v["ts"] < ALERTED_KEEP_DAYS * 86400}
    s["checked"] = {k: v for k, v in s["checked"].items() if now - v["ts"] < 6 * 3600}
    if isinstance(s.get("call_log"), dict):
        s["call_log"] = {
            k: v for k, v in s["call_log"].items()
            if isinstance(v, dict) and isinstance(v.get("ts"), (int, float)) and now - v["ts"] < 40 * 86400
        }
    s["last_run"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1, sort_keys=True)
    os.replace(tmp, STATE_PATH)


def recently_checked(state, ca):
    c = state["checked"].get(ca)
    if not c:
        return False
    ttl = {"hard": BLOCKED_CACHE_MIN, "soft": SOFT_CACHE_MIN, "prefail": PREFAIL_CACHE_MIN,
           "pass": SOFT_CACHE_MIN}.get(c.get("kind"), SOFT_CACHE_MIN)
    return time.time() - c["ts"] < ttl * 60


# ------------------------------------------------------------------ X hook
def x_hook(candidates):
    """Optional hook for an X (Twitter) source. Unused for now.
    If X_BEARER_TOKEN is set you can search recent tweets here for Solana contract
    addresses (32-44 base58 chars) and return them as a list of mints to add to the
    candidate pool. Return [] to do nothing."""
    if not os.environ.get("X_BEARER_TOKEN"):
        return []
    return []


# ------------------------------------------------------------------ candidates
def valid_ca(s):
    return isinstance(s, str) and 32 <= len(s) <= 44 and re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]+", s) is not None \
        and s not in (SOL_MINT, USDC_MINT)


def pull_candidates(state):
    """Returns (ordered list of mints, per-source report, gecko pool-address hints)."""
    sources = {}   # name -> [mints]
    report = {}

    # DexScreener profiles
    d, e = get_json("https://api.dexscreener.com/token-profiles/latest/v1")
    if isinstance(d, list):
        sources["dex_profiles"] = [x["tokenAddress"] for x in d if x.get("chainId") == "solana"]
    report["dex_profiles"] = f"{len(sources.get('dex_profiles', []))}" if d is not None else f"fail {e}"

    # DexScreener search (pairs come back with data; we only use the mints)
    found = []
    ok = 0
    for q in ("pump", "solana meme", "pumpswap"):
        d, e = get_json("https://api.dexscreener.com/latest/dex/search", params={"q": q}, tries=2)
        if isinstance(d, dict):
            ok += 1
            ps = [p for p in d.get("pairs") or [] if p.get("chainId") == "solana"]
            ps.sort(key=lambda p: -((p.get("volume") or {}).get("h1") or 0))
            found += [p["baseToken"]["address"] for p in ps]
        time.sleep(0.3)
    sources["dex_search"] = found
    report["dex_search"] = f"{len(found)} ({ok}/3 queries ok)"

    # GeckoTerminal trending + new pools (free tier is ~30 calls/min; keep it small)
    for kind, pages in (("trending_pools", (1, 2)), ("new_pools", (1, 2))):
        mints, okp, last = [], 0, None
        for pg in pages:
            d, e = get_json(f"https://api.geckoterminal.com/api/v2/networks/solana/{kind}",
                            params={"page": pg}, tries=2,
                            headers={"Accept": "application/json;version=20230302"})
            if not isinstance(d, dict):
                last = e
                if e == "HTTP 429":
                    break
                continue
            okp += 1
            for p in d.get("data") or []:
                bt = (((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
                mints.append(bt.replace("solana_", ""))
            time.sleep(0.5)
        sources[f"gecko_{kind}"] = mints
        report[f"gecko_{kind}"] = f"{len(mints)} ({okp} pages)" if okp else f"fail {last}"

    sources["x_hook"] = x_hook(sources)

    # Round-robin merge so one noisy source can't eat the cap. Trending first.
    order = ["gecko_trending_pools", "dex_profiles", "dex_search", "gecko_new_pools", "x_hook"]
    out, seen = [], set()
    queues = [list(sources.get(n, [])) for n in order]
    skipped_cached = 0
    while any(queues) and len(out) < MAX_CANDIDATES:
        for q in queues:
            while q:
                ca = q.pop(0)
                if not valid_ca(ca) or ca in seen:
                    continue
                seen.add(ca)
                if ca in state["alerted"] or recently_checked(state, ca):
                    skipped_cached += 1
                    continue
                out.append(ca)
                break
            if len(out) >= MAX_CANDIDATES:
                break
    report["_dedup_total"] = len(seen)
    report["_skipped_cached_or_alerted"] = skipped_cached
    return out, report


# ------------------------------------------------------------------ pre-filter
def fetch_pairs(cas):
    """Best (highest liquidity) pair per mint via DexScreener batch endpoint (30 per call)."""
    best = {}
    for i in range(0, len(cas), 30):
        chunk = cas[i:i + 30]
        d, e = get_json("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(chunk))
        if not isinstance(d, list):
            log("dexscreener batch failed:", e)
            continue
        for p in d:
            ca = (p.get("baseToken") or {}).get("address")
            if ca not in chunk:
                continue
            liq = (p.get("liquidity") or {}).get("usd") or 0
            good_q = (p.get("quoteToken") or {}).get("address") in (SOL_MINT, USDC_MINT)
            key = (good_q, liq)   # prefer SOL/USDC-quoted pairs, then deepest liquidity
            if ca not in best or key > best[ca][0]:
                best[ca] = (key, p)
        time.sleep(0.3)
    return {ca: v[1] for ca, v in best.items()}


def num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def prefilter(ca, p):
    """Returns (ok, reason, metrics)."""
    now_ms = time.time() * 1000
    mc = num(p.get("marketCap") or p.get("fdv"))
    liq = num((p.get("liquidity") or {}).get("usd"))
    created = p.get("pairCreatedAt")
    age_min = (now_ms - created) / 60000 if created else None
    pc = p.get("priceChange") or {}
    m5, h1 = num(pc.get("m5")), num(pc.get("h1"))
    tx = p.get("txns") or {}
    b1, s1 = num((tx.get("h1") or {}).get("buys")), num((tx.get("h1") or {}).get("sells"))
    b5, s5 = num((tx.get("m5") or {}).get("buys")), num((tx.get("m5") or {}).get("sells"))
    m = dict(ca=ca, name=(p.get("baseToken") or {}).get("name", "?"), sym=(p.get("baseToken") or {}).get("symbol", "?"),
             mc=mc, liq=liq, age_min=age_min, m5=m5, h1=h1, b1=b1, s1=s1, b5=b5, s5=s5,
             vol1h=num((p.get("volume") or {}).get("h1")), pair=p.get("pairAddress"), dex=p.get("dexId"),
             url=p.get("url") or f"https://dexscreener.com/solana/{p.get('pairAddress')}",
             quote=(p.get("quoteToken") or {}).get("address"))
    if m["quote"] not in (SOL_MINT, USDC_MINT):
        return False, "odd quote token", m
    if not (MC_MIN <= mc <= MC_MAX):
        return False, f"MC ${mc:,.0f} out of range", m
    if liq < LIQ_MIN:
        return False, f"liq ${liq:,.0f} < ${LIQ_MIN:,}", m
    if liq < LIQ_MIN_PCT_OF_MC * mc:
        return False, f"liq only {liq / mc:.0%} of MC", m
    if age_min is None or age_min < AGE_MIN_MINUTES:
        return False, f"too new ({age_min and round(age_min)} min)", m
    if h1 <= H1_CHANGE_MIN:
        return False, f"1h change {h1:+.0f}%", m
    if s1 <= 0:
        if b1 < 20:
            return False, "no sells yet / too little data", m
    elif b1 / s1 < BUY_SELL_RATIO_MIN:
        return False, f"1h buys/sells {b1 / s1:.2f} < {BUY_SELL_RATIO_MIN}", m
    if m5 < 0 and s5 > b5:
        return False, f"red on 5m ({m5:+.0f}%) with sells leading", m
    if m5 <= -DROP_FROM_HIGH_MAX:
        return False, f"dropped {m5:.0f}% in 5m", m
    if m5 >= M5_SPIKE_MAX:
        return False, f"5m spike {m5:+.0f}%", m
    return True, "ok", m


def gecko_momentum(survivors):
    """Adds m15/m30 price changes from GeckoTerminal (one batch call) to approximate drop-from-high."""
    pools = [m["pair"] for m in survivors if m.get("pair")]
    res = {}
    for i in range(0, len(pools), 30):
        chunk = pools[i:i + 30]
        d, e = get_json("https://api.geckoterminal.com/api/v2/networks/solana/pools/multi/" + ",".join(chunk),
                        tries=2, headers={"Accept": "application/json;version=20230302"})
        if not isinstance(d, dict):
            log("gecko multi failed:", e)
            continue
        for p in d.get("data") or []:
            a = p.get("attributes") or {}
            res[a.get("address")] = a.get("price_change_percentage") or {}
    return res


def drop_check(m, pcs):
    """Worst drop vs 5m/15m/30m/1h-ago price approximates drop from recent high."""
    pc = pcs or {}
    vals = {"5m": m["m5"], "15m": num(pc.get("m15"), None) if pc.get("m15") is not None else None,
            "30m": num(pc.get("m30"), None) if pc.get("m30") is not None else None, "1h": m["h1"]}
    m["m15"], m["m30"] = vals["15m"], vals["30m"]
    for k, v in vals.items():
        if v is not None and v <= -DROP_FROM_HIGH_MAX:
            return False, f"down {v:.0f}% vs {k} ago (dumping)"
    return True, "ok"


def buy_volume_check(m):
    """Buy vs sell USD volume over the latest ~300 trades (up to 1h) from GeckoTerminal. Fails open on API error."""
    time.sleep(1.5)   # GeckoTerminal free tier is ~30 calls/min
    d, e = get_json(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{m['pair']}/trades",
                    tries=3, headers={"Accept": "application/json;version=20230302"})
    if not isinstance(d, dict):
        log(f"trades unavailable for {m['sym']} ({e}); skipping buy-volume check")
        m["buyvol_note"] = f"trades unavailable ({e})"
        return True, "no trade data"
    cutoff = time.time() - 3600
    buy = sell = 0.0
    for t in d.get("data") or []:
        a = t.get("attributes") or {}
        try:
            ts = datetime.fromisoformat(a["block_timestamp"].replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError, AttributeError):
            continue
        if ts < cutoff:
            continue
        v = num(a.get("volume_in_usd"))
        if a.get("kind") == "buy":
            buy += v
        elif a.get("kind") == "sell":
            sell += v
    m["buy_usd"], m["sell_usd"] = buy, sell
    if buy + sell < 500:
        return True, "too few recent trades to judge"
    if buy < sell:
        return False, f"sell volume leads (${sell:,.0f} sells vs ${buy:,.0f} buys, recent trades)"
    return True, "ok"


# ------------------------------------------------------------------ RugCheck
def window_max_count(vals, max_ratio=None, tol=None):
    """vals sorted ascending (positive). Max number of values in a window where
    max <= min*max_ratio (ratio mode)."""
    best = 0
    j = 0
    for i in range(len(vals)):
        while vals[i] > vals[j] * max_ratio:
            j += 1
        best = max(best, i - j + 1)
    return best


def rug_analyze(ca):
    """Returns (verdict, reason, info). verdict in pass | hard | soft | error."""
    r, e = get_json(f"https://api.rugcheck.xyz/v1/tokens/{ca}/report", timeout=20, tries=3)
    if not isinstance(r, dict):
        return "error", f"RugCheck unavailable ({e})", {}
    info = {}
    markets = r.get("markets") or []
    pools = set(filter(None, (r.get("knownAccounts") or {}).keys()))
    for mk in markets:
        for k in ("pubkey", "liquidityA", "liquidityB"):
            if mk.get(k):
                pools.add(mk[k])
    supply = 0
    for mk in markets:
        s = (mk.get("mintAAccount") or {}).get("supply")
        if s:
            supply = s
            break
    tok = r.get("token") or {}
    supply = supply or tok.get("supply") or 0

    holders = [h for h in (r.get("topHolders") or [])
               if h.get("address") not in pools and h.get("owner") not in pools]
    pcts = [num(h.get("pct")) for h in holders]
    top_wallet = max(pcts) if pcts else 0.0
    top10 = sum(sorted(pcts, reverse=True)[:10])
    creator = r.get("creator")
    creator_pct = 0.0
    for h in holders:
        if creator and creator in (h.get("address"), h.get("owner")):
            creator_pct = max(creator_pct, num(h.get("pct")))
    if supply and r.get("creatorBalance"):
        creator_pct = max(creator_pct, num(r["creatorBalance"]) / supply * 100)
    nets = r.get("insiderNetworks") or []
    net_pcts = [(num(n.get("currentHolding")) / supply * 100) if supply else 0.0 for n in nets]
    ins_total, ins_one = sum(net_pcts), (max(net_pcts) if net_pcts else 0.0)
    info.update(holders=r.get("totalHolders"), creator_pct=creator_pct, insiders=ins_total, top_wallet=top_wallet,
                top10=top10, mint_off=r.get("mintAuthority") is None, freeze_off=r.get("freezeAuthority") is None,
                score=r.get("score_normalised"))

    # LP lock: only enforced for non-PumpSwap / non-bonding-curve AMMs
    lp_note = "burned (PumpSwap)"
    for mk in markets:
        mt = (mk.get("marketType") or "").lower()
        lp = mk.get("lp") or {}
        usd = num(lp.get("quoteUSD")) + num(lp.get("baseUSD"))
        if mt in ("pump_fun_amm", "pumpswap", "pump_fun", "pumpfun"):
            continue
        if usd < 2000:
            continue
        locked = num(lp.get("lpLockedPct"))
        lp_note = f"{locked:.0f}% locked/burned ({mt})"
        if locked < LP_MIN_LOCKED_PCT:
            info["lp"] = lp_note
            return "hard", f"LP not locked ({locked:.0f}% on {mt})", info
    info["lp"] = lp_note

    if r.get("rugged"):
        return "hard", "RugCheck says rugged", info
    if r.get("mintAuthority") is not None:
        return "hard", "mint authority set", info
    if r.get("freezeAuthority") is not None:
        return "hard", "freeze authority set", info
    if creator_pct > CREATOR_MAX_PCT:
        return "hard", f"creator holds {creator_pct:.1f}%", info
    for rk in r.get("risks") or []:
        name = (rk.get("name") or "")
        if "copycat" in name.lower():
            return "hard", f"copycat risk ({name})", info
        if (rk.get("level") or "").lower() == "danger":
            return "hard", f"danger risk: {name}", info
    if ins_total > INSIDER_TOTAL_MAX_PCT:
        return "hard", f"insider networks hold {ins_total:.1f}%", info
    if ins_one > INSIDER_ONE_MAX_PCT:
        return "hard", f"one insider network holds {ins_one:.1f}%", info
    if top_wallet > TOP_WALLET_MAX_PCT:
        return "hard", f"top wallet {top_wallet:.1f}%", info
    if top10 > TOP10_MAX_PCT:
        return "hard", f"top 10 hold {top10:.1f}%", info

    topn = sorted(pcts, reverse=True)[:BUNDLE_TOP_N]
    asc = sorted(p for p in topn if p > 0)
    if len(asc) >= SAME_BALANCE_COUNT:
        n = window_max_count(asc, max_ratio=(1 + SAME_BALANCE_TOL) / (1 - SAME_BALANCE_TOL))
        if n >= SAME_BALANCE_COUNT:
            return "hard", f"same-balance bundle ({n} of top {len(topn)} within +-5%)", info
    small = [p for p in asc if p < DIST_BUNDLE_EACH_UNDER]
    if len(small) >= DIST_BUNDLE_COUNT:
        n = window_max_count(small, max_ratio=DIST_BUNDLE_MAX_RATIO)
        if n >= DIST_BUNDLE_COUNT:
            return "hard", f"distributed bundle ({n} of top {len(topn)} in a narrow band under 1%)", info
    return "pass", "ok", info


# ------------------------------------------------------------------ rank + alert
def rank_score(m, info, prev_holders=None, prev_ts=None):
    age = m["age_min"]
    age_s = max(0.0, 1 - min(age, 360) / 360)               # newer = better
    mc_s = max(0.0, 1 - min(m["mc"], MC_MAX) / MC_MAX)      # smaller = better
    ratio = m["b1"] / max(m["s1"], 1)
    ratio_s = min(ratio, 3) / 3
    h = info.get("holders") or 0
    growth = h / max(age, 1)                                 # holders per minute of life
    if prev_holders and prev_ts and h > prev_holders:
        growth = max(growth, (h - prev_holders) / max((time.time() - prev_ts) / 60, 1))
    growth_s = min(growth, 10) / 10
    return 0.3 * age_s + 0.2 * mc_s + 0.25 * ratio_s + 0.25 * growth_s


def confidence(m, info):
    c = 45
    ratio = m["b1"] / max(m["s1"], 1)
    c += min(10, (ratio - 1.2) * 8)
    c += min(8, (m["liq"] / m["mc"] - 0.25) * 30)
    c += 5 if (info.get("holders") or 0) >= 500 else 0
    c += 4 if (info.get("holders") or 0) >= 1500 else 0
    c -= max(0, info["top10"] - 15) * 0.8
    c -= info["insiders"] * 1.5
    c -= 6 if m["age_min"] < 60 else 0
    c -= 5 if m["m5"] > 25 else 0
    c += 4 if m["age_min"] > 180 else 0
    return int(max(25, min(70, round(c))))


def fmt_money(x):
    return f"${x / 1000:,.0f}K" if x < 1_000_000 else f"${x / 1e6:,.2f}M"


def fmt_age(mins):
    return f"{mins:.0f} min" if mins < 120 else f"{mins / 60:.1f} hours" if mins < 2880 else f"{mins / 1440:.1f} days"


def build_alert(m, info):
    ratio = m["b1"] / max(m["s1"], 1)
    why = f"1h price {m['h1']:+.0f}%, 1h buys/sells {int(m['b1'])}/{int(m['s1'])} ({ratio:.1f}x)"
    if m.get("buy_usd") is not None and m.get("sell_usd") is not None:
        why += f", recent buy volume ${m['buy_usd']:,.0f} vs sell ${m['sell_usd']:,.0f}"
    conf = confidence(m, info)
    return "\n".join([
        "BUY WITH ONLY HALF YOUR MONEY",
        "🤖 Auto Scan (automated, no human review)",
        "",
        f"{m['name']} (${m['sym']})",
        f"CA: {m['ca']}",
        f"Fomo: https://fomo.family/tokens/solana/{m['ca']}",
        f"DexScreener: {m['url']}",
        "",
        f"MC: {fmt_money(m['mc'])} | Liquidity: {fmt_money(m['liq'])} | Age: {fmt_age(m['age_min'])}",
        f"Why it's moving: {why}",
        f"Safety: dev {info['creator_pct']:.1f}%, insiders {info['insiders']:.1f}%, top wallet {info['top_wallet']:.1f}%, "
        f"top 10 {info['top10']:.1f}%, mint/freeze {'off' if info['mint_off'] and info['freeze_off'] else 'ON'}, LP {info['lp']}",
        "",
        "Take profit: +30–60%; on a runner sell most at +100%",
        "Stop: about -25%",
        "Hold: about 15–30 minutes",
        f"Long term: {conf}% confident ({'steady buying and healthy liquidity' if conf >= 50 else 'short-term play, treat as a quick trade'})",
        "",
        "Not financial advice, DYOR.",
    ])


def redact(s, token):
    return s.replace(token, "***") if token else s


def post_telegram(text, token, chat_id, reply_markup=None):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    err = "no response"
    for i in range(3):
        try:
            r = SESSION.post(url, json=payload, timeout=15)
            if r.status_code == 429:
                wait = 3
                try:
                    wait = min(int(r.json().get("parameters", {}).get("retry_after", 3)), 20)
                except Exception:
                    pass
                time.sleep(wait)
                continue
            if r.status_code == 200 and r.json().get("ok"):
                return True, "sent"
            return False, f"Telegram HTTP {r.status_code}: {redact(r.text[:150], token)}"
        except requests.RequestException as e:
            err = type(e).__name__          # never print the exception text (it contains the URL)
            time.sleep(2)
    return False, f"Telegram error: {err}"


# ------------------------------------------------------------------ main
def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID") or DEFAULT_CHAT_ID
    if not DRY_RUN and not token:
        log("TELEGRAM_BOT_TOKEN is not set (add it as a repo secret). Use DRY_RUN=1 to test without it.")
        return 1
    log(f"start | DRY_RUN={DRY_RUN} | chat={chat_id}")
    state = load_state()
    try:
        followups.run(state, token, DRY_RUN, chat_id)
    except Exception as e:
        log("followups error:", redact(f"{type(e).__name__}: {e}", token))
    now = time.time()
    summary = {"candidates": 0, "prefilter_pass": 0, "deep_pass": 0, "posted": 0}
    blocked = []

    cands, rep = pull_candidates(state)
    log("sources:", json.dumps(rep))
    summary["candidates"] = len(cands)
    if not cands:
        log("no candidates (all sources failed or everything already checked)")
        if not DRY_RUN or os.environ.get("STATE_PATH"):
            save_state(state)
        return 0

    pairs = fetch_pairs(cands)
    log(f"dexscreener pairs for {len(pairs)}/{len(cands)} candidates")
    survivors = []
    reasons = {}
    for ca in cands:
        p = pairs.get(ca)
        if not p:
            reasons["no DexScreener pair"] = reasons.get("no DexScreener pair", 0) + 1
            state["checked"][ca] = {"ts": now, "kind": "prefail", "why": "no pair"}
            continue
        ok, why, m = prefilter(ca, p)
        if ok:
            survivors.append(m)
        else:
            key = re.sub(r"[\d$,.+\-%]+", "#", why)
            reasons[key] = reasons.get(key, 0) + 1
            state["checked"][ca] = {"ts": now, "kind": "prefail", "why": why[:80]}
    log("pre-filter blocks:", json.dumps(reasons))

    if survivors:
        pcs = gecko_momentum(survivors)
        kept = []
        for m in survivors:
            ok, why = drop_check(m, pcs.get(m["pair"]))
            if ok:
                kept.append(m)
            else:
                blocked.append((m, why))
                state["checked"][m["ca"]] = {"ts": now, "kind": "prefail", "why": why[:80]}
        survivors = kept
    summary["prefilter_pass"] = len(survivors)
    log(f"{len(survivors)} survive the pre-filter:", ", ".join(f"{m['sym']}(${m['mc'] / 1000:.0f}K)" for m in survivors))

    # deep check, best-looking first (newer, smaller, stronger buy ratio)
    survivors.sort(key=lambda m: -(0.4 * (1 - min(m["age_min"], 360) / 360) + 0.3 * (1 - m["mc"] / MC_MAX)
                                   + 0.3 * min(m["b1"] / max(m["s1"], 1), 3) / 3))
    passed = []
    for m in survivors[:MAX_DEEP_CHECKS]:
        if over_budget():
            log("time budget reached, skipping remaining deep checks")
            break
        verdict, why, info = rug_analyze(m["ca"])
        time.sleep(0.5)
        prev = state["checked"].get(m["ca"]) or {}
        if verdict == "pass":
            ph = prev.get("holders")
            if ph and info.get("holders") and info["holders"] < ph * 0.95:
                verdict, why = "soft", f"holders falling ({ph} -> {info['holders']})"
        if verdict == "pass":
            ok, why = buy_volume_check(m)
            if not ok:
                verdict = "soft"
        if verdict == "pass":
            passed.append((m, info, prev))
            state["checked"][m["ca"]] = {"ts": now, "kind": "pass", "holders": info.get("holders")}
        else:
            blocked.append((m, why))
            kind = "hard" if verdict == "hard" else "soft"
            state["checked"][m["ca"]] = {"ts": now, "kind": kind, "why": why[:80], "holders": info.get("holders")}
    summary["deep_pass"] = len(passed)

    passed.sort(key=lambda t: -rank_score(t[0], t[1], t[2].get("holders"), t[2].get("ts")))
    posted = 0
    for m, info, _ in passed[:MAX_POSTS]:
        text = build_alert(m, info)
        if DRY_RUN:
            print("\n----- DRY RUN: would post to Telegram -----\n" + text + "\n-------------------------------------------\n")
            posted += 1
            continue
        ok, msg = post_telegram(text, token, chat_id, links.vip_keyboard(m["ca"], m.get("url")))
        log(f"post {m['sym']}: {msg}")
        if ok:
            called = time.time()
            state["alerted"][m["ca"]] = {
                "ca": m["ca"],
                "ts": called,
                "name": m["name"],
                "sym": m["sym"],
                "mc": round(m["mc"]),
                "called_at": datetime.fromtimestamp(called, timezone.utc).isoformat(timespec="seconds"),
                "pair_url": m.get("url"),
            }
            state.setdefault("call_log", {})[m["ca"]] = dict(state["alerted"][m["ca"]])
            try:
                followups.maybe_teaser(state, token, DRY_RUN)
            except Exception as e:
                log("teaser error:", redact(f"{type(e).__name__}: {e}", token))
            posted += 1
    summary["posted"] = posted
    for m, why in blocked:
        log(f"BLOCKED {m['sym']} ${m['mc'] / 1000:.0f}K: {why}")
    for m, info, _ in passed[MAX_POSTS:]:
        log(f"passed but not posted (cap): {m['sym']}")

    log("summary:", json.dumps(summary), "| http:", json.dumps(STATS))
    if not DRY_RUN or os.environ.get("STATE_PATH"):
        save_state(state)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # never leak a token through a traceback; keep the job green so state is still committed
        tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        log("unexpected error:", redact(f"{type(e).__name__}: {e}", tok))
        sys.exit(0)

#!/usr/bin/env python3
"""Standalone Solana meme-coin scanner (no AI). Runs on GitHub Actions.

Each run: read recent X posts for Solana contract addresses, plus DexScreener
and GeckoTerminal lists -> pre-filter -> RugCheck -> post at most MAX_POSTS
passing coins to Telegram.

Env vars:
  TELEGRAM_BOT_TOKEN  GitHub Actions secret; never printed or written anywhere
  TELEGRAM_CHAT_ID    required for a live post (no chat id is built into the code)
  DRY_RUN             "1" = print the alert instead of posting
  X_BEARER_TOKEN      app bearer token for X recent search
  X_API_KEY           optional; with X_API_SECRET, used only if X_BEARER_TOKEN is empty
  X_API_SECRET        optional partner to X_API_KEY
  AXIOM_REF_LINK      optional override of the Axiom referral button
  FOMO_REF_LINK       optional override of the Fomo referral button
  PHANTOM_REFERRAL_URL  optional override of the Phantom buy button (default is the public referral link)
  PHANTOM_REFERRAL_ID   optional username; used only when PHANTOM_REFERRAL_URL is empty
  HEARTBEAT           "1" = post a status ping (off unless set)
  HEARTBEAT_MINUTES   gap between pings, default 360, minimum 5
  REPLY_START         "1" = answer private /start messages (off unless set)
  STATE_PATH          optional, default state.json next to this file
"""
import base64
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

import requests

import community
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
X_LOOKBACK_MINUTES = 15      # recent-search window, overlaps a late 5-minute cron
# =================================================================================

# ======== DexScreener fallback (separate from the X scan above) ========
# Runs only after this many X scans in a row post nothing. Then it resets.
DEX_FALLBACK_ENABLED = True
DEX_FALLBACK_EMPTY_SCANS = 3
DEX_FALLBACK_CANDIDATES = 1000
# Chains the example coins actually trade on (DexScreener chain ids).
DEX_CHAINS = ("solana", "robinhood")
# Patterns, not buy-now calls. Swap these when you want a new example set.
EXAMPLE_COINS = (
    {"chain": "solana", "ca": "NV2RYH954cTJ3ckFUpvfqaQXU4ARqqDH3562nFSpump"},
    {"chain": "robinhood", "ca": "0x9fae5c14252275bea63cb5bcaac9793cd87c1e18"},
    {"chain": "solana", "ca": "A5uLjxNRJEJeR7gUGYGJJePXkFC6Wijq7neJnh3s5AaL"},
    {"chain": "solana", "ca": "7jHGjfwer6d7eMjvPuHJdxpRxsQk7TDZ7BxVyHEFpump"},
)
# Quote tokens seen on those examples. X scan still allows only SOL and USDC.
WBTC_MINT = "3NZ9JMVBmGAqocybic2c7LQCJScmgsAZ6vQqTDzcqmJh"
ANT_MINT = "0xbbB6c29bCc3a1028A2B54310DF73F4F7A3bcB373"
USDG_MINT = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
# Gates. Same numbers as the X scan except liquidity-vs-MC, which the thinnest
# example (TwoStrangers) sits near 7.5%. Rug-check ceilings match the X scan.
DEX_MC_MIN = 20_000
DEX_MC_MAX = 1_500_000
DEX_LIQ_MIN = 20_000
DEX_LIQ_MIN_PCT_OF_MC = 0.07
DEX_AGE_MIN_MINUTES = 15
DEX_AGE_MAX_MINUTES = 0          # 0 = no maximum. Being young is a score, not a ban.
DEX_VOL_MIN = 1_000              # 1h volume, USD. 0 would match the X scan's lack of a floor.
DEX_HOLDERS_MIN = 0              # RugCheck holder count. 0 = no extra floor (X scan has none).
DEX_H1_CHANGE_MIN = 0.0
DEX_BUY_SELL_RATIO_MIN = 1.1
DEX_M5_SPIKE_MAX = 50.0
DEX_DROP_FROM_HIGH_MAX = 30.0
DEX_CREATOR_MAX_PCT = 3.0
DEX_INSIDER_TOTAL_MAX_PCT = 10.0
DEX_INSIDER_ONE_MAX_PCT = 10.0
DEX_TOP_WALLET_MAX_PCT = 8.0
DEX_TOP10_MAX_PCT = 25.0
DEX_LP_MIN_LOCKED_PCT = 90.0
# ========================================================================

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
DEX_QUOTES = {
    "solana": (SOL_MINT, USDC_MINT, WBTC_MINT),
    "robinhood": (ANT_MINT, USDG_MINT),
}
UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get("STATE_PATH") or os.path.join(HERE, "state.json")
DRY_RUN = os.environ.get("DRY_RUN", "") == "1"
X_HITS = {}          # mint -> source post url found on X this run
PROFILE_IMAGES = {}  # mint -> https logo from DexScreener token profiles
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


# ------------------------------------------------------------------ X / Twitter
_CA_RE = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")
_PUMP_RE = re.compile(r"pump\.fun/(?:coin/)?([1-9A-HJ-NP-Za-km-z]{32,44})", re.I)
_X_QUERY = '("pump.fun" OR "dexscreener.com/solana" OR "CA:") -is:retweet'


def actions_warning(msg):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning::{msg}", flush=True)


def extract_cas(text):
    """Solana mints pasted in a post or in a pump.fun link. Quotes and the SOL/USDC mints are ignored."""
    if not text:
        return []
    found, seen = [], set()
    for ca in _PUMP_RE.findall(text):
        if valid_ca(ca) and ca not in seen:
            seen.add(ca)
            found.append(ca)
    for ca in _CA_RE.findall(text):
        if valid_ca(ca) and ca not in seen:
            seen.add(ca)
            found.append(ca)
    return found


def tweet_status_url(tweet):
    tid = str((tweet or {}).get("id") or "")
    if tid.isdigit():
        return f"https://x.com/i/web/status/{tid}"
    return ""


def mints_from_tweets(tweets):
    """Fill X_HITS with the newest post url per mint. Returns mints in first-seen order."""
    out, seen = [], set()
    for tweet in tweets or []:
        if not isinstance(tweet, dict):
            continue
        parts = [tweet.get("text") or ""]
        for u in (tweet.get("entities") or {}).get("urls") or []:
            if isinstance(u, dict):
                parts.append(u.get("expanded_url") or "")
                parts.append(u.get("unwound_url") or "")
        url = tweet_status_url(tweet)
        for ca in extract_cas("\n".join(parts)):
            if url and ca not in X_HITS:
                X_HITS[ca] = url
            if ca in seen:
                continue
            seen.add(ca)
            out.append(ca)
    return out


def x_error_detail(response):
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    detail = body.get("detail") or body.get("title") or ""
    errs = body.get("errors") or []
    if errs and isinstance(errs, list) and isinstance(errs[0], dict):
        detail = errs[0].get("message") or detail
    return str(detail)[:180]


def x_get(url, token, params):
    """GET recent search. The bearer token stays in the header and is never logged."""
    err = None
    for i in range(2):
        try:
            STATS["http_calls"] += 1
            r = SESSION.get(url, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=15)
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                if i == 0 and not over_budget():
                    time.sleep(2)
                    continue
                break
            if r.status_code != 200:
                detail = x_error_detail(r)
                return None, (f"HTTP {r.status_code} {detail}").strip()
            return r.json(), None
        except requests.RequestException:
            err = "RequestException"
            if i == 0:
                time.sleep(1)
    STATS["http_fail"] += 1
    return None, err


def app_bearer(key, secret):
    """Exchange an API key and secret for an app-only bearer. The token is not logged."""
    basic = base64.b64encode(f"{key}:{secret}".encode()).decode()
    try:
        STATS["http_calls"] += 1
        r = SESSION.post(
            "https://api.x.com/oauth2/token",
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {basic}"},
            timeout=15,
        )
    except requests.RequestException:
        STATS["http_fail"] += 1
        return "", "RequestException"
    if r.status_code != 200:
        STATS["http_fail"] += 1
        return "", f"HTTP {r.status_code}"
    try:
        access = (r.json() or {}).get("access_token") or ""
    except ValueError:
        return "", "bad json"
    if not access:
        return "", "no access_token"
    return access, ""


def x_credentials():
    token = os.environ.get("X_BEARER_TOKEN", "").strip()
    if token:
        return token, ""
    key = os.environ.get("X_API_KEY", "").strip()
    secret = (os.environ.get("X_API_SECRET") or os.environ.get("X_API_KEY_SECRET") or "").strip()
    if key and secret:
        return app_bearer(key, secret)
    return "", "missing"


def x_hook(_sources):
    """Search recent X posts and return Solana mints mentioned in them."""
    token, err = x_credentials()
    if not token:
        if err == "missing":
            log("X scan skipped: set secret X_BEARER_TOKEN, or both X_API_KEY and X_API_SECRET")
            actions_warning("X scan skipped because X_BEARER_TOKEN is not set")
        else:
            log("X scan: could not exchange the API key for a bearer token:", err)
            actions_warning("X scan failed to get a bearer token from X_API_KEY")
        return []
    start = (datetime.now(timezone.utc) - timedelta(minutes=X_LOOKBACK_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data, err = x_get(
        "https://api.x.com/2/tweets/search/recent",
        token,
        {
            "query": _X_QUERY,
            "max_results": 25,
            "start_time": start,
            "tweet.fields": "created_at,entities",
        },
    )
    if not isinstance(data, dict):
        log("X search failed:", err)
        if err and ("401" in err or "403" in err or "402" in err):
            log("Recent search needs an X app whose plan includes search. A write-only free app cannot read posts.")
        actions_warning("X search failed")
        return []
    tweets = data.get("data") or []
    if not isinstance(tweets, list):
        tweets = []
    mints = mints_from_tweets(tweets)
    log(f"X search: {len(tweets)} posts, {len(mints)} contract addresses")
    return mints


# ------------------------------------------------------------------ candidates
def valid_ca(s):
    return isinstance(s, str) and 32 <= len(s) <= 44 and re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]+", s) is not None \
        and s not in (SOL_MINT, USDC_MINT)


def pull_candidates(state):
    """Returns (ordered list of mints, per-source report)."""
    sources = {}   # name -> [mints]
    report = {}
    X_HITS.clear()
    PROFILE_IMAGES.clear()

    # DexScreener profiles (also the only place the logo URL is published for new tokens)
    d, e = get_json("https://api.dexscreener.com/token-profiles/latest/v1")
    if isinstance(d, list):
        mints = []
        for x in d:
            if not isinstance(x, dict) or x.get("chainId") != "solana":
                continue
            addr = x.get("tokenAddress")
            if not isinstance(addr, str):
                continue
            mints.append(addr)
            icon = x.get("icon")
            if isinstance(icon, str) and icon.startswith("https://"):
                PROFILE_IMAGES[addr] = icon
        sources["dex_profiles"] = mints
    report["dex_profiles"] = f"{len(sources.get('dex_profiles', []))}" if d is not None else f"fail {e}"

    # Profiles are logos only. Candidates on a normal run come from X.
    # The big DexScreener list runs later, and only after several empty X scans.
    try:
        sources["x_hook"] = x_hook(sources)
    except Exception as e:
        log("X scan error:", type(e).__name__)
        sources["x_hook"] = []
    report["x_hook"] = str(len(sources.get("x_hook") or []))
    report["dex_profiles_icons"] = report.pop("dex_profiles", "0")

    order = ["x_hook"]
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


def _lim(limits, key, default):
    if not limits or key not in limits or limits[key] is None:
        return default
    return limits[key]


def prefilter(ca, p, limits=None):
    """Returns (ok, reason, metrics). limits=None keeps the X-scan gates."""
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
    raw_price = num(p.get("priceUsd"), None)
    price = raw_price if raw_price and raw_price > 0 else None
    pinfo = p.get("info") or {}
    image = str((pinfo.get("imageUrl")) or PROFILE_IMAGES.get(ca) or "")
    if not image.startswith("https://"):
        image = ""
    socials = {"twitter": False, "telegram": False, "website": bool(pinfo.get("websites"))}
    for row in pinfo.get("socials") or []:
        if isinstance(row, dict) and row.get("url"):
            kind = str(row.get("type") or "").lower()
            if kind in socials:
                socials[kind] = True
    chain = p.get("chainId") or "solana"
    m = dict(ca=ca, name=(p.get("baseToken") or {}).get("name", "?"), sym=(p.get("baseToken") or {}).get("symbol", "?"),
             mc=mc, liq=liq, age_min=age_min, m5=m5, h1=h1, b1=b1, s1=s1, b5=b5, s5=s5,
             vol1h=num((p.get("volume") or {}).get("h1")), pair=p.get("pairAddress"), dex=p.get("dexId"),
             url=p.get("url") or f"https://dexscreener.com/{chain}/{p.get('pairAddress')}",
             quote=(p.get("quoteToken") or {}).get("address"), price=price, image=image,
             socials=socials, chain=chain)
    mc_min = _lim(limits, "mc_min", MC_MIN)
    mc_max = _lim(limits, "mc_max", MC_MAX)
    liq_min = _lim(limits, "liq_min", LIQ_MIN)
    liq_pct = _lim(limits, "liq_pct", LIQ_MIN_PCT_OF_MC)
    age_min_gate = _lim(limits, "age_min", AGE_MIN_MINUTES)
    age_max = _lim(limits, "age_max", 0)
    vol_min = _lim(limits, "vol_min", 0)
    h1_min = _lim(limits, "h1_min", H1_CHANGE_MIN)
    buy_sell = _lim(limits, "buy_sell", BUY_SELL_RATIO_MIN)
    m5_spike = _lim(limits, "m5_spike", M5_SPIKE_MAX)
    drop_max = _lim(limits, "drop_max", DROP_FROM_HIGH_MAX)
    quotes = None if not limits else limits.get("quotes")
    if quotes is None:
        quotes = (SOL_MINT, USDC_MINT)
    quote = m["quote"] or ""
    if quote not in quotes and quote.lower() not in {q.lower() for q in quotes}:
        return False, "odd quote token", m
    if not (mc_min <= mc <= mc_max):
        return False, f"MC ${mc:,.0f} out of range", m
    if liq < liq_min:
        return False, f"liq ${liq:,.0f} < ${liq_min:,}", m
    if mc <= 0 or liq < liq_pct * mc:
        return False, f"liq only {liq / mc:.0%} of MC" if mc else "liq only 0% of MC", m
    if age_min is None or age_min < age_min_gate:
        return False, f"too new ({age_min and round(age_min)} min)", m
    if age_max and age_min > age_max:
        return False, f"too old ({round(age_min)} min)", m
    if vol_min and m["vol1h"] < vol_min:
        return False, f"1h volume ${m['vol1h']:,.0f} < ${vol_min:,.0f}", m
    if h1 <= h1_min:
        return False, f"1h change {h1:+.0f}%", m
    if s1 <= 0:
        if b1 < 20:
            return False, "no sells yet / too little data", m
    elif b1 / s1 < buy_sell:
        return False, f"1h buys/sells {b1 / s1:.2f} < {buy_sell}", m
    if m5 < 0 and s5 > b5:
        return False, f"red on 5m ({m5:+.0f}%) with sells leading", m
    if m5 <= -drop_max:
        return False, f"dropped {m5:.0f}% in 5m", m
    if m5 >= m5_spike:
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


def drop_check(m, pcs, drop_max=None):
    """Worst drop vs 5m/15m/30m/1h-ago price approximates drop from recent high."""
    if drop_max is None:
        drop_max = DROP_FROM_HIGH_MAX
    pc = pcs or {}
    vals = {"5m": m["m5"], "15m": num(pc.get("m15"), None) if pc.get("m15") is not None else None,
            "30m": num(pc.get("m30"), None) if pc.get("m30") is not None else None, "1h": m["h1"]}
    m["m15"], m["m30"] = vals["15m"], vals["30m"]
    for k, v in vals.items():
        if v is not None and v <= -drop_max:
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


def rug_analyze(ca, limits=None):
    """Returns (verdict, reason, info). verdict in pass | hard | soft | error.

    limits=None uses the X-scan rug ceilings. The DexScreener pass passes its own copy.
    """
    creator_max = _lim(limits, "creator_max", CREATOR_MAX_PCT)
    insider_total_max = _lim(limits, "insider_total", INSIDER_TOTAL_MAX_PCT)
    insider_one_max = _lim(limits, "insider_one", INSIDER_ONE_MAX_PCT)
    top_wallet_max = _lim(limits, "top_wallet", TOP_WALLET_MAX_PCT)
    top10_max = _lim(limits, "top10", TOP10_MAX_PCT)
    lp_min = _lim(limits, "lp_min", LP_MIN_LOCKED_PCT)
    holders_min = _lim(limits, "holders_min", 0)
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
        if locked < lp_min:
            info["lp"] = lp_note
            return "hard", f"LP not locked ({locked:.0f}% on {mt})", info
    info["lp"] = lp_note

    if r.get("rugged"):
        return "hard", "RugCheck says rugged", info
    if r.get("mintAuthority") is not None:
        return "hard", "mint authority set", info
    if r.get("freezeAuthority") is not None:
        return "hard", "freeze authority set", info
    if creator_pct > creator_max:
        return "hard", f"creator holds {creator_pct:.1f}%", info
    for rk in r.get("risks") or []:
        name = (rk.get("name") or "")
        if "copycat" in name.lower():
            return "hard", f"copycat risk ({name})", info
        if (rk.get("level") or "").lower() == "danger":
            return "hard", f"danger risk: {name}", info
    if ins_total > insider_total_max:
        return "hard", f"insider networks hold {ins_total:.1f}%", info
    if ins_one > insider_one_max:
        return "hard", f"one insider network holds {ins_one:.1f}%", info
    if holders_min and (info.get("holders") or 0) < holders_min:
        return "hard", f"holders {info.get('holders') or 0} < {holders_min}", info
    if top_wallet > top_wallet_max:
        return "hard", f"top wallet {top_wallet:.1f}%", info
    if top10 > top10_max:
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


def fmt_stat_money(x):
    if x < 1000:
        return f"${x:,.0f}"
    return fmt_money(x)


def fmt_price(x):
    if x >= 1:
        return f"${x:,.2f}"
    if x >= 0.01:
        return f"${x:.4f}"
    return f"${x:.8f}"


def html_escape(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def safe_href(url):
    if not isinstance(url, str):
        return ""
    url = url.strip()
    if not url.startswith("https://"):
        return ""
    if any(c in url for c in ' "<>'):
        return ""
    return url


def fmt_age(mins):
    return f"{mins:.0f} min" if mins < 120 else f"{mins / 60:.1f} hours" if mins < 2880 else f"{mins / 1440:.1f} days"


def alert_variant(ca, n):
    """Stable pick so the same coin keeps the same wording, and others differ."""
    h = 0
    for ch in str(ca or ""):
        h = (h * 33 + ord(ch)) & 0xFFFFFFFF
    return h % n if n else 0


def build_alert(m, info):
    """Conversational caption. Confidence % and the 15–30 min hold are unchanged."""
    name = html_escape(m["name"])
    sym = html_escape(str(m["sym"]).lstrip("$"))
    v = alert_variant(m.get("ca"), 3)
    ratio = m["b1"] / max(m["s1"], 1)
    why = f"Up {m['h1']:+.0f}% on the hour. Buys {int(m['b1'])}, sells {int(m['s1'])} ({ratio:.1f}x)."
    if m.get("buy_usd") is not None and m.get("sell_usd") is not None:
        why += f" Recent buys ${m['buy_usd']:,.0f}, sells ${m['sell_usd']:,.0f}."
    conf = confidence(m, info)
    openers = (
        "🚨 <b>Hey, quick one</b>",
        "🚨 <b>Alright, look at this</b>",
        "🚨 <b>This just cleared the checks</b>",
    )
    sizes = (
        "Only put in half of what you were about to.",
        "Half size on this. Don't get cute.",
        "If you take it, use half the size you had in mind.",
    )
    takes = (
        "I'd skim some around +30–60%, and most of it if it actually doubles.",
        "Take profit around +30–60%. If it runs to +100%, sell most.",
        "Pay yourself around +30–60%. A real runner, I'm out of most by +100%.",
    )
    stops = (
        "If it's down about 25%, I'm out.",
        "Stop is about -25% for me.",
        "Down about 25% and I'd cut it.",
    )
    holds = (
        "I'd give it about 15–30 minutes.",
        "The hold I'm using is about 15–30 minutes.",
        "Check back in about 15–30 minutes.",
    )
    if conf >= 50:
        feels = (
            f"I'm {conf}% sure this coin is a longer hold.",
            f"I'm {conf}% sure this one can be held longer than a quick flip.",
            f"Longer hold, not a scalp. I'm {conf}% sure.",
        )
    else:
        feels = (
            f"I'm only {conf}% sure, so I'd treat this as a quick trade.",
            f"This feels like a quick trade. I'm {conf}% sure.",
            f"I wouldn't sit in it. I'm {conf}% sure, so in and out.",
        )
    dex_notes = (
        "I didn't see this on X. DexScreener is where it turned up.",
        "This one came from the DexScreener scan, not from a tweet.",
        "Heads up, this is a DexScreener find, not an X post.",
    )
    lines = [
        openers[v],
        "It passed the safety checks. Still a meme coin.",
        "",
        f"🪙 <b>{name}</b>",
        f"${sym}",
    ]
    if m.get("source") == "dexscreener":
        lines += ["", dex_notes[v]]
    lines += [
        "",
        "📋 <b>Contract</b>",
        "Tap to copy",
        f"<code>{html_escape(m['ca'])}</code>",
        "",
        "📊 <b>Where it sits</b>",
    ]
    if m.get("price"):
        lines.append(f"Price  ·  {fmt_price(m['price'])}")
    lines.append(f"Market cap  ·  {fmt_money(m['mc'])}")
    lines.append(f"Liquidity  ·  {fmt_money(m['liq'])}")
    if m.get("vol1h") is not None:
        lines.append(f"Volume 1h  ·  {fmt_stat_money(m['vol1h'])}")
    holders = info.get("holders")
    if isinstance(holders, (int, float)):
        lines.append(f"Holders  ·  {int(holders):,}")
    if m.get("age_min") is not None:
        lines.append(f"Age  ·  {fmt_age(m['age_min'])}")
    mint_freeze = "off" if info["mint_off"] and info["freeze_off"] else "ON"
    lines += [
        "",
        "🛡️ <b>Safety</b>",
        f"Dev  ·  {info['creator_pct']:.1f}%",
        f"Insiders  ·  {info['insiders']:.1f}%",
        f"Top wallet  ·  {info['top_wallet']:.1f}%",
        f"Top 10  ·  {info['top10']:.1f}%",
        f"Mint / freeze  ·  {mint_freeze}",
        f"LP  ·  {html_escape(info['lp'])}",
        "",
        "📈 <b>Why it's moving</b>",
        html_escape(why),
    ]
    tweet = safe_href(m.get("tweet_url"))
    if tweet:
        lines += ["", "📡 <b>The post</b>", f'<a href="{tweet}">Here it is on X</a>']
    lines += [
        "",
        takes[v],
        stops[v],
        holds[v],
        feels[v],
        "",
        sizes[v],
        "Not financial advice, DYOR.",
    ]
    return "\n".join(lines)


def _fit_font(text, path, size, max_w):
    from PIL import ImageFont
    size = int(size)
    while size > 28:
        font = ImageFont.truetype(path, size)
        if font.getlength(text) <= max_w:
            return font
        size -= 4
    return ImageFont.truetype(path, max(size, 28))


def render_banner(m, out_path):
    """Branded square used when DexScreener has no logo. No prices or stats."""
    from PIL import Image, ImageDraw, ImageFont
    bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    if not os.path.exists(bold):
        bold = reg
    W = H = 1080
    bg = (8, 9, 14)
    gold = (232, 197, 71)
    cream = (245, 240, 230)
    muted = (186, 176, 150)
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 36), fill=gold)
    d.rectangle((0, H - 36, W, H), fill=gold)
    d.rectangle((70, 180, W - 70, 900), outline=gold, width=4)
    name = " ".join(str(m.get("name") or "New coin").split())
    sym = "$" + str(m.get("sym") or "?").lstrip("$").strip()
    if os.path.exists(bold):
        brand = ImageFont.truetype(bold, 42)
        kicker = ImageFont.truetype(reg if os.path.exists(reg) else bold, 36)
        name_font = _fit_font(name, bold, 92, 860)
        sym_font = _fit_font(sym, bold, 72, 860)
        foot = ImageFont.truetype(reg if os.path.exists(reg) else bold, 36)
    else:
        brand = kicker = name_font = sym_font = foot = ImageFont.load_default()
    d.text((W / 2, 280), "MEME COIN LOUNGE", font=brand, fill=gold, anchor="mt")
    d.text((W / 2, 360), "Auto scan", font=kicker, fill=muted, anchor="mt")
    d.text((W / 2, 500), name, font=name_font, fill=cream, anchor="mt")
    d.text((W / 2, 640), sym, font=sym_font, fill=gold, anchor="mt")
    d.rectangle((390, 760, 690, 768), fill=gold)
    d.text((W / 2, 820), "Safety checks passed", font=foot, fill=cream, anchor="mt")
    img.save(out_path, "PNG")
    return out_path


def redact(s, token):
    return s.replace(token, "***") if token else s


def telegram_payload(text, chat_id, reply_markup=None, photo_url=None):
    """sendPhoto when a real logo URL is short enough for a caption, otherwise sendMessage."""
    photo = photo_url if isinstance(photo_url, str) and photo_url.startswith("https://") and len(text) <= 1024 else ""
    if photo:
        payload = {"chat_id": chat_id, "photo": photo, "caption": text, "parse_mode": "HTML"}
        method = "sendPhoto"
    else:
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        method = "sendMessage"
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return method, payload


def _tg_send(token, method, payload):
    url = f"https://api.telegram.org/bot{token}/{method}"
    err = "no response"
    for _ in range(3):
        try:
            r = SESSION.post(url, json=payload, timeout=20)
            if r.status_code == 429:
                wait = 3
                try:
                    wait = min(int(r.json().get("parameters", {}).get("retry_after", 3)), 20)
                except (ValueError, TypeError, AttributeError):
                    pass
                time.sleep(wait)
                err = "HTTP 429"
                continue
            if r.status_code == 200 and r.json().get("ok"):
                return True, "sent"
            return False, f"Telegram HTTP {r.status_code}: {redact(r.text[:150], token)}"
        except requests.RequestException:
            err = "RequestException"  # the exception text contains the request URL
            time.sleep(2)
    return False, f"Telegram error: {err}"


def _tg_send_photo_file(token, chat_id, text, reply_markup, path):
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    data = {"chat_id": str(chat_id), "caption": text, "parse_mode": "HTML"}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)
    err = "no response"
    for _ in range(3):
        try:
            with open(path, "rb") as f:
                r = SESSION.post(
                    url,
                    data=data,
                    files={"photo": ("alert.png", f, "image/png")},
                    timeout=30,
                )
            if r.status_code == 429:
                time.sleep(3)
                err = "HTTP 429"
                continue
            if r.status_code == 200 and r.json().get("ok"):
                return True, "sent"
            return False, f"Telegram HTTP {r.status_code}: {redact(r.text[:150], token)}"
        except requests.RequestException:
            err = "RequestException"
            time.sleep(2)
        except OSError:
            return False, "banner file missing"
    return False, f"Telegram error: {err}"


def post_telegram(text, token, chat_id, reply_markup=None, photo_url=None, photo_path=None):
    """Prefer a real logo URL, then a generated banner file, then text."""
    caption_ok = len(text) <= 1024
    if caption_ok and isinstance(photo_url, str) and photo_url.startswith("https://"):
        method, payload = telegram_payload(text, chat_id, reply_markup, photo_url)
        ok, msg = _tg_send(token, method, payload)
        if ok:
            return True, msg
        log("logo post failed, trying banner:", msg)
    if caption_ok and photo_path and os.path.exists(photo_path):
        ok, msg = _tg_send_photo_file(token, chat_id, text, reply_markup, photo_path)
        if ok:
            return True, msg
        log("banner post failed, sending text:", msg)
    method, payload = telegram_payload(text, chat_id, reply_markup, None)
    return _tg_send(token, method, payload)


# ------------------------------------------------------------------ optional telegram extras
START_TEXT = "\n".join([
    "👋 Scanner bot is on.",
    "",
    "Every 5 minutes it reads public X posts and Solana market data.",
    "A coin is posted only when the safety checks pass.",
    "Alerts are automated. Not financial advice.",
    "",
    "Size small: buy with only half your money.",
])


def dex_fallback_enabled():
    raw = os.environ.get("DEX_FALLBACK", "").strip().lower()
    if raw in ("0", "false", "off", "no"):
        return False
    if raw in ("1", "true", "on", "yes"):
        return True
    return DEX_FALLBACK_ENABLED


def dex_empty_limit():
    raw = os.environ.get("DEX_FALLBACK_EMPTY_SCANS", "").strip()
    try:
        n = int(raw) if raw else DEX_FALLBACK_EMPTY_SCANS
    except ValueError:
        n = DEX_FALLBACK_EMPTY_SCANS
    return max(1, n)


def dex_candidate_cap():
    raw = os.environ.get("DEX_FALLBACK_CANDIDATES", "").strip()
    try:
        n = int(raw) if raw else DEX_FALLBACK_CANDIDATES
    except ValueError:
        n = DEX_FALLBACK_CANDIDATES
    return max(1, min(n, 1000))


def dex_gate():
    return dict(
        mc_min=DEX_MC_MIN, mc_max=DEX_MC_MAX, liq_min=DEX_LIQ_MIN, liq_pct=DEX_LIQ_MIN_PCT_OF_MC,
        age_min=DEX_AGE_MIN_MINUTES, age_max=DEX_AGE_MAX_MINUTES, vol_min=DEX_VOL_MIN,
        h1_min=DEX_H1_CHANGE_MIN, buy_sell=DEX_BUY_SELL_RATIO_MIN, m5_spike=DEX_M5_SPIKE_MAX,
        drop_max=DEX_DROP_FROM_HIGH_MAX, creator_max=DEX_CREATOR_MAX_PCT,
        insider_total=DEX_INSIDER_TOTAL_MAX_PCT, insider_one=DEX_INSIDER_ONE_MAX_PCT,
        top_wallet=DEX_TOP_WALLET_MAX_PCT, top10=DEX_TOP10_MAX_PCT, lp_min=DEX_LP_MIN_LOCKED_PCT,
        holders_min=DEX_HOLDERS_MIN,
    )


def valid_for_chain(ca, chain):
    if chain == "solana":
        return valid_ca(ca)
    if chain == "robinhood":
        return isinstance(ca, str) and re.fullmatch(r"0x[0-9a-fA-F]{40}", ca) is not None
    return False


def _seen_ca(state, ca):
    if not ca:
        return True
    alerted = state.get("alerted") or {}
    checked = state.get("checked") or {}
    if ca in alerted or (ca in checked and recently_checked(state, ca)):
        return True
    if str(ca).startswith("0x"):
        low = ca.lower()
        if any(str(k).lower() == low for k in alerted):
            return True
        if low in checked and recently_checked(state, low):
            return True
    return False


def early_runner_score(m):
    """0 to 1. Young, buying, liquidity in the example band, some volume, socials if DexScreener has them."""
    age = m.get("age_min")
    if age is None:
        age_s = 0.2
    elif age <= 36 * 60:
        age_s = 1 - 0.25 * (age / (36 * 60))
    elif age <= 72 * 60:
        age_s = 0.55
    else:
        age_s = 0.15
    buy_s = min(max(m["b1"] / max(m["s1"], 1), 0), 3) / 3
    liq_r = (m["liq"] / m["mc"]) if m.get("mc") else 0
    if 0.07 <= liq_r <= 0.35:
        liq_s = 1.0
    elif liq_r > 0.35:
        liq_s = 0.7
    else:
        liq_s = max(0.0, liq_r / 0.07)
    vol_s = min(m.get("vol1h") or 0, 40_000) / 40_000
    chg = 1.0 if (m.get("h1") or 0) > 0 else 0.25
    soc = m.get("socials") or {}
    soc_s = (0.6 if soc.get("twitter") else 0) + (0.2 if soc.get("telegram") else 0) + (0.2 if soc.get("website") else 0)
    return 0.30 * age_s + 0.25 * buy_s + 0.20 * liq_s + 0.15 * vol_s * chg + 0.10 * soc_s


def combined_pick_score(m, info, prev_holders=None, prev_ts=None):
    """Half 'looks like those early runners', half the usual strength score. Rug fails never get here."""
    return 0.5 * early_runner_score(m) + 0.5 * rank_score(m, info, prev_holders, prev_ts)


_DEX_QUERIES = (
    "pump", "pumpswap", "meme", "pepe", "bonk", "inu", "dog", "cat", "ai", "wif",
    "frog", "moon", "doge", "robinhood", "a", "b", "c", "d", "e", "f", "g", "h",
)


def collect_dex_candidates(state, cap):
    """Up to `cap` Solana and Robinhood mints. Search is paced under DexScreener's limit."""
    found = {}  # key -> (chain, ca, pair or None)
    cap = max(1, min(int(cap), 1000))

    def add(chain, ca, pair=None):
        if len(found) >= cap or chain not in DEX_CHAINS or not valid_for_chain(ca, chain):
            return
        key = ca.lower() if str(ca).startswith("0x") else ca
        if key in found or _seen_ca(state, ca) or _seen_ca(state, key):
            return
        found[key] = (chain, ca, pair if isinstance(pair, dict) else None)

    d, _e = get_json("https://api.dexscreener.com/token-profiles/latest/v1")
    if isinstance(d, list):
        for row in d:
            if isinstance(row, dict):
                add(row.get("chainId"), row.get("tokenAddress"))
                icon = row.get("icon")
                addr = row.get("tokenAddress")
                if isinstance(icon, str) and icon.startswith("https://") and isinstance(addr, str):
                    PROFILE_IMAGES[addr] = icon
    if not over_budget():
        d, _e = get_json("https://api.dexscreener.com/token-boosts/top/v1")
        if isinstance(d, list):
            for row in d:
                if isinstance(row, dict):
                    add(row.get("chainId"), row.get("tokenAddress"))
    for q in _DEX_QUERIES:
        if len(found) >= cap or over_budget():
            break
        d, _e = get_json("https://api.dexscreener.com/latest/dex/search", params={"q": q}, tries=2)
        time.sleep(0.25)
        if not isinstance(d, dict):
            continue
        for p in d.get("pairs") or []:
            if not isinstance(p, dict):
                continue
            base = (p.get("baseToken") or {}).get("address")
            add(p.get("chainId"), base, p)
            if len(found) >= cap:
                break
    items = list(found.values())[:cap]
    log(f"DexScreener fallback pool: {len(items)} (cap {cap})")
    return items


def _pairs_for_items(items):
    """Batch token lookups, 30 at a time. Reuse a pair the search already returned."""
    best = {}
    need = {}
    for chain, ca, pair in items:
        key = ca.lower() if str(ca).startswith("0x") else ca
        if isinstance(pair, dict):
            best[key] = pair
        else:
            need.setdefault(chain, []).append(ca)
    for chain, cas in need.items():
        for i in range(0, len(cas), 30):
            if over_budget():
                log("time budget reached during DexScreener batch")
                return best
            chunk = cas[i:i + 30]
            d, e = get_json("https://api.dexscreener.com/tokens/v1/" + chain + "/" + ",".join(chunk), tries=2)
            time.sleep(0.22)
            if not isinstance(d, list):
                log("dexscreener batch failed:", e)
                continue
            for p in d:
                if not isinstance(p, dict):
                    continue
                addr = (p.get("baseToken") or {}).get("address")
                if not addr:
                    continue
                key = addr.lower() if str(addr).startswith("0x") else addr
                liq = (p.get("liquidity") or {}).get("usd") or 0
                if key not in best or liq > ((best[key].get("liquidity") or {}).get("usd") or 0):
                    best[key] = p
    return best


def deliver_alert(state, token, chat_id, m, info):
    """Post one paid alert. Queue a free-group copy when this coin is the Nth."""
    text = build_alert(m, info)
    keyboard = links.vip_keyboard(m["ca"], m.get("url"), m.get("tweet_url"))
    logo = m.get("image") if isinstance(m.get("image"), str) and m["image"].startswith("https://") else ""
    photo_path = None
    if not logo:
        try:
            fd, photo_path = tempfile.mkstemp(suffix=".png", prefix="alert-")
            os.close(fd)
            render_banner(m, photo_path)
        except Exception as e:
            log("banner skipped:", type(e).__name__)
            photo_path = None
    meta = {"ca": m["ca"], "name": m.get("name"), "sym": m.get("sym"), "photo": logo,
            "chart": m.get("url") or "", "tweet": m.get("tweet_url") or ""}
    if DRY_RUN:
        print("\n----- DRY RUN: would post to Telegram -----\n" + text)
        print("photo:", logo or "branded banner (no logo from DexScreener)")
        print("buttons:", json.dumps(keyboard))
        print("-------------------------------------------\n")
        if photo_path:
            try:
                os.remove(photo_path)
            except OSError:
                pass
        if community.consider_free_share(state, text, meta):
            log(f"queued free share for {m.get('sym')} in {community.free_delay_minutes()} min")
        _remember_call(state, m)
        return True
    try:
        ok, msg = post_telegram(text, token, chat_id, keyboard, logo, photo_path)
    finally:
        if photo_path:
            try:
                os.remove(photo_path)
            except OSError:
                pass
    log(f"post {m.get('sym')}: {msg}")
    if not ok:
        return False
    _remember_call(state, m)
    if community.consider_free_share(state, text, meta):
        log(f"queued free share for {m.get('sym')} in {community.free_delay_minutes()} min")
    try:
        followups.maybe_teaser(state, token, DRY_RUN)
    except Exception as e:
        log("teaser error:", redact(f"{type(e).__name__}: {e}", token))
    return True


def _remember_call(state, m):
    called = time.time()
    rec = {
        "ca": m["ca"],
        "ts": called,
        "name": m["name"],
        "sym": m["sym"],
        "mc": round(m["mc"]),
        "called_at": datetime.fromtimestamp(called, timezone.utc).isoformat(timespec="seconds"),
        "pair_url": m.get("url"),
        "chain": m.get("chain") or "solana",
    }
    if m.get("tweet_url"):
        rec["tweet_url"] = m["tweet_url"]
    state.setdefault("alerted", {})[m["ca"]] = rec
    state.setdefault("call_log", {})[m["ca"]] = dict(rec)


def run_dex_fallback(state, token, chat_id):
    """One post at most. Nothing if every coin fails the gates or the rug check."""
    gate = dex_gate()
    items = collect_dex_candidates(state, dex_candidate_cap())
    pairs = _pairs_for_items(items)
    now = time.time()
    survivors = []
    for chain, ca, _pair in items:
        key = ca.lower() if str(ca).startswith("0x") else ca
        p = pairs.get(key)
        if not p:
            state["checked"][key] = {"ts": now, "kind": "prefail", "why": "no pair"}
            continue
        limits = dict(gate)
        limits["quotes"] = DEX_QUOTES.get(chain) or DEX_QUOTES["solana"]
        ok, why, m = prefilter(ca, p, limits)
        m["source"] = "dexscreener"
        if ok:
            survivors.append(m)
        else:
            state["checked"][key] = {"ts": now, "kind": "prefail", "why": why[:80]}
    log(f"DexScreener pre-filter: {len(survivors)} of {len(items)}")
    if not survivors or over_budget():
        return 0
    sol_pairs = [m["pair"] for m in survivors if m.get("chain") == "solana" and m.get("pair")]
    pcs = gecko_momentum([{"pair": x} for x in sol_pairs[:30]]) if sol_pairs else {}
    kept = []
    for m in survivors:
        ok, why = drop_check(m, pcs.get(m.get("pair")), gate["drop_max"])
        if ok:
            kept.append(m)
        else:
            state["checked"][m["ca"]] = {"ts": now, "kind": "prefail", "why": why[:80]}
    survivors = kept
    survivors.sort(key=early_runner_score, reverse=True)
    passed = []
    for m in survivors[:MAX_DEEP_CHECKS]:
        if over_budget():
            log("time budget reached, skipping remaining rug checks")
            break
        if m.get("chain") != "solana":
            log(f"skip {m['sym']}: RugCheck only covers Solana")
            state["checked"][m["ca"]] = {"ts": now, "kind": "soft", "why": "no solana rug check"}
            continue
        verdict, why, info = rug_analyze(m["ca"], gate)
        time.sleep(0.5)
        if verdict == "pass":
            passed.append((m, info))
            state["checked"][m["ca"]] = {"ts": now, "kind": "pass", "holders": info.get("holders")}
        else:
            kind = "hard" if verdict == "hard" else "soft"
            state["checked"][m["ca"]] = {"ts": now, "kind": kind, "why": why[:80], "holders": info.get("holders")}
            log(f"BLOCKED {m['sym']}: {why}")
    if not passed:
        log("DexScreener fallback: nothing passed")
        return 0
    passed.sort(key=lambda t: -combined_pick_score(t[0], t[1]))
    m, info = passed[0]
    if deliver_alert(state, token, chat_id, m, info):
        log(f"DexScreener posted {m['sym']} (combined score, 1 max)")
        return 1
    return 0


def heartbeat_minutes():
    raw = os.environ.get("HEARTBEAT_MINUTES", "").strip()
    try:
        n = int(raw)
    except ValueError:
        n = 360
    return max(5, n)


def heartbeat_text(checked=None):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "🟢 <b>Scanner is live</b>",
        "",
        f"The scheduled check just ran ({stamp}).",
    ]
    if isinstance(checked, int):
        lines.append(f"Coins checked this run: {checked}.")
    lines += ["This is a status ping, not a coin call.", "Not financial advice."]
    return "\n".join(lines)


def maybe_heartbeat(state, token, chat_id, checked=None):
    """Off unless HEARTBEAT=1. This is the only live-status post."""
    if os.environ.get("HEARTBEAT", "").strip() != "1":
        return
    last = state.get("heartbeat_ts")
    gap = heartbeat_minutes() * 60
    if isinstance(last, (int, float)) and time.time() - last < gap:
        return
    text = heartbeat_text(checked)
    if DRY_RUN or not token or not chat_id:
        print("\n----- HEARTBEAT (not sent) -----\n" + text + "\n-------------------------------\n")
        return
    ok, msg = post_telegram(text, token, chat_id)
    log("heartbeat:", msg)
    if ok:
        state["heartbeat_ts"] = time.time()


def reply_starts(state, token):
    """Off unless REPLY_START=1. Answers private /start only. Does not invent stats."""
    if os.environ.get("REPLY_START", "").strip() != "1":
        return
    if DRY_RUN or not token:
        log("start replies skipped (need a live token and REPLY_START=1)")
        return
    params = {"timeout": 0, "allowed_updates": json.dumps(["message"])}
    offset = state.get("tg_update_offset")
    if isinstance(offset, int):
        params["offset"] = offset
    url = f"https://api.telegram.org/bot{token}/getUpdates"
    try:
        r = SESSION.get(url, params=params, timeout=15)
    except requests.RequestException:
        log("start replies skipped: RequestException")
        return
    try:
        body = r.json()
    except ValueError:
        log("start replies skipped: bad json")
        return
    if r.status_code != 200 or not body.get("ok"):
        log("start replies skipped:", f"HTTP {r.status_code}")
        return
    next_offset = offset if isinstance(offset, int) else None
    for upd in body.get("result") or []:
        if not isinstance(upd, dict):
            continue
        uid = upd.get("update_id")
        if isinstance(uid, int):
            next_offset = uid + 1
        msg = upd.get("message") or {}
        chat = msg.get("chat") or {}
        text = str(msg.get("text") or "").strip()
        if chat.get("type") != "private" or not text.startswith("/start"):
            continue
        ok, note = post_telegram(START_TEXT, token, chat.get("id"))
        log("start reply:", note)
        if not ok:
            # Retry this update next run instead of skipping it or repeating earlier replies.
            next_offset = uid if isinstance(uid, int) else offset
            break
    if isinstance(next_offset, int):
        state["tg_update_offset"] = next_offset


def persist(state, token, chat_id, checked=None):
    try:
        maybe_heartbeat(state, token, chat_id, checked)
    except Exception as e:
        log("heartbeat error:", redact(f"{type(e).__name__}: {e}", token))
    if not DRY_RUN or os.environ.get("STATE_PATH"):
        save_state(state)


def flush_free_queue(state, token):
    chat = links.free_chat_id()
    for item in community.pop_due_free(state):
        text = community.free_caption(item)
        kb = community.free_keyboard(item)
        logo = item.get("photo") if isinstance(item.get("photo"), str) and item["photo"].startswith("https://") else ""
        photo_path = None
        if not logo:
            try:
                fd, photo_path = tempfile.mkstemp(suffix=".png", prefix="free-")
                os.close(fd)
                render_banner({"name": item.get("name") or "Coin", "sym": item.get("sym") or "?"}, photo_path)
            except Exception as e:
                log("free banner skipped:", type(e).__name__)
                photo_path = None
        if DRY_RUN or not token or not chat:
            print("\n----- FREE DELAYED (not sent) -----\n" + text + "\n")
            if photo_path:
                try:
                    os.remove(photo_path)
                except OSError:
                    pass
            continue
        try:
            ok, msg = post_telegram(text, token, chat, kb, logo, photo_path)
        finally:
            if photo_path:
                try:
                    os.remove(photo_path)
                except OSError:
                    pass
        log("free delayed", item.get("sym"), msg)
        if not ok:
            community.requeue_free(state, item)


def _latest_mc(rows):
    found = {}
    by_chain = {}
    for r in rows:
        by_chain.setdefault(r.get("chain") or "solana", []).append(r["ca"])
    for chain, cas in by_chain.items():
        for i in range(0, len(cas), 30):
            chunk = cas[i:i + 30]
            d, _e = get_json("https://api.dexscreener.com/tokens/v1/" + chain + "/" + ",".join(chunk), tries=2)
            if not isinstance(d, list):
                continue
            for p in d:
                if not isinstance(p, dict):
                    continue
                addr = (p.get("baseToken") or {}).get("address")
                mc = num(p.get("marketCap") or p.get("fdv"), None)
                if addr and mc and mc > 0:
                    found[addr] = mc
                    found[addr.lower()] = mc
            time.sleep(0.2)
    return found


def maybe_daily_recap(state, token, chat_id):
    if not community.recap_due(state):
        return
    now = time.time()
    rows = community.calls_since(state, now - 86400, now)
    mcs = _latest_mc(rows) if rows else {}
    for r in rows:
        cur = mcs.get(r["ca"]) or mcs.get(str(r["ca"]).lower())
        if cur:
            r["current_mc"] = cur
            r["pct"] = (cur - r["mc"]) / r["mc"] * 100.0
        else:
            r["pct"] = None
    text = community.recap_text(rows)
    if not text:
        community.mark_recap(state)
        log("daily recap: no calls in the last 24h")
        return
    chats = []
    if chat_id:
        chats.append(chat_id)
    free = links.free_chat_id()
    if free and free not in chats:
        chats.append(free)
    if DRY_RUN or not token:
        print("\n----- DAILY RECAP (not sent) -----\n" + text + "\n")
        return
    sent = False
    for chat in chats:
        ok, msg = post_telegram(text, token, chat)
        log("daily recap:", msg)
        sent = sent or ok
    if sent:
        community.mark_recap(state)


def maybe_poll(state, token, chat_id):
    if not community.poll_due(state) or not chat_id:
        return
    if DRY_RUN or not token:
        log("poll skipped (off, or dry run)")
        return
    url = f"https://api.telegram.org/bot{token}/sendPoll"
    try:
        r = SESSION.post(url, json={
            "chat_id": chat_id,
            "question": community.POLL_QUESTION,
            "options": community.POLL_OPTIONS,
            "is_anonymous": True,
        }, timeout=20)
        ok = r.status_code == 200 and r.json().get("ok")
    except requests.RequestException:
        ok = False
    log("poll:", "sent" if ok else "not sent")
    if ok:
        community.mark_poll(state)


# ------------------------------------------------------------------ main
def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = links.vip_chat_id()
    if not DRY_RUN and not token:
        log("TELEGRAM_BOT_TOKEN is not set (add it as a repo secret). Use DRY_RUN=1 to test without it.")
        return 1
    if not DRY_RUN and not chat_id:
        log("TELEGRAM_CHAT_ID is not set. Add it as a repository variable or secret.")
        return 1
    log(f"start | DRY_RUN={DRY_RUN} | chat={'set' if chat_id else 'unset'}")
    state = load_state()
    try:
        reply_starts(state, token)
    except Exception as e:
        log("start reply error:", redact(f"{type(e).__name__}: {e}", token))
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
        log("X scan: no contract addresses this run")

    pairs = fetch_pairs(cands) if cands else {}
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
        hit = X_HITS.get(ca)
        if hit:
            m["tweet_url"] = hit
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
        m["source"] = "x"
        if deliver_alert(state, token, chat_id, m, info):
            posted += 1
    summary["posted"] = posted
    for m, why in blocked:
        log(f"BLOCKED {m['sym']} ${m['mc'] / 1000:.0f}K: {why}")
    for m, info, _ in passed[MAX_POSTS:]:
        log(f"passed but not posted (cap): {m['sym']}")

    if summary["posted"] > 0:
        state["x_empty_streak"] = 0
        log("X posted a coin, empty streak reset")
    else:
        streak = int(state.get("x_empty_streak") or 0) + 1
        state["x_empty_streak"] = streak
        log(f"X empty streak {streak}/{dex_empty_limit()}")
        if dex_fallback_enabled() and streak >= dex_empty_limit():
            try:
                n = run_dex_fallback(state, token, chat_id)
                summary["dex_posted"] = n
            except Exception as e:
                log("dex fallback error:", redact(f"{type(e).__name__}: {e}", token))
            state["x_empty_streak"] = 0
            log("DexScreener fallback done, streak reset")
    try:
        flush_free_queue(state, token)
    except Exception as e:
        log("free queue error:", redact(f"{type(e).__name__}: {e}", token))
    try:
        maybe_daily_recap(state, token, chat_id)
    except Exception as e:
        log("daily recap error:", redact(f"{type(e).__name__}: {e}", token))
    try:
        maybe_poll(state, token, chat_id)
    except Exception as e:
        log("poll error:", redact(f"{type(e).__name__}: {e}", token))
    log("summary:", json.dumps(summary), "| http:", json.dumps(STATS))
    persist(state, token, chat_id, summary.get("candidates"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # never leak a token through a traceback; keep the job green so state is still committed
        tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        log("unexpected error:", redact(f"{type(e).__name__}: {e}", tok))
        sys.exit(0)

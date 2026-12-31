#!/usr/bin/env python3
"""Standalone Solana meme-coin scanner (no AI). Runs on GitHub Actions.

Each run: read recent X posts for Solana contract addresses, plus DexScreener
and GeckoTerminal lists -> pre-filter -> RugCheck -> post at most MAX_POSTS
passing coins to Telegram.

Env vars:
  TELEGRAM_BOT_TOKEN  GitHub Actions secret; never printed or written anywhere
  TELEGRAM_CHAT_ID    required for a live post (no chat id is built into the code)
  DRY_RUN             "1" = print the alert instead of posting
  TWITTERAPI_IO_KEY   TwitterAPI.io key; primary X source when set. Never printed.
  X_BEARER_TOKEN      app bearer token for X recent search (fallback if TwitterAPI.io is unset or fails)
  X_API_KEY           optional; with X_API_SECRET, used only if X_BEARER_TOKEN is empty
  X_API_SECRET        optional partner to X_API_KEY
  TWITTERAPI_PAGES    optional, default 1 page per TwitterAPI.io query
  TWITTERAPI_LOOKBACK_MIN  optional since_time window in minutes, default 40
  TWITTERAPI_ACCOUNT_EVERY optional scans between key-account last_tweets, default 3
  TWITTERAPI_ACCOUNTS optional comma-separated handles, default elonmusk
  AXIOM_REF_LINK      optional override of the Axiom referral button
  FOMO_REF_LINK       optional override of the Fomo referral button
  PHANTOM_REFERRAL_URL  optional override of the Phantom buy button (default is the public referral link)
  PHANTOM_REFERRAL_ID   optional username; used only when PHANTOM_REFERRAL_URL is empty
  STATE_PATH          optional, default state.json next to this file
"""
import base64
import json
import os
import re
import shutil
import signal
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

import requests

import alertcard
import decisionlog
import evm_safety
import followups
import ink_safety
import holders
import links
import narratives
import statsbook
import templates
import trial
import twitterapi_client

# ============================ THRESHOLDS (edit these) ============================
MC_MIN = 8_000               # market cap range, USD (lowered from 20K so early $8K-$20K coins are checked)
MC_MAX = 400_000             # early VIP calls only. The broad DexScreener fallback keeps 1.5M.
LIQ_MIN = 10_000  # liquidity floor, USD (lowered from 20K so clean free-mode coins are checked; safety checks unchanged)
LIQ_MIN_PCT_OF_MC = 0.15     # liquidity must also be >= this share of market cap
AGE_MIN_MINUTES = 3          # pair must be at least this old (lowered from 5)
AGE_MAX_MINUTES = 24 * 60    # early VIP calls only. 0 on the broad fallback means no maximum.
H1_CHANGE_MIN = 0.0          # 1h price change must be above this (%)
BUY_SELL_RATIO_MIN = 1.1     # 1h buys / sells (count)
MIN_SELLS_H1 = 10            # at least this many sells in the last hour (closes the zero-sell loophole)
VOL_LIQ_MIN_RATIO = 0.5      # 1h volume must be at least this share of liquidity
MIN_UNIQUE_BUYERS_H1 = 50    # GeckoTerminal unique buyers in the last hour, when that feed returns them
MAX_BUYS_PER_BUYER = 6       # buys in the last hour / unique buyers
DEPLOYER_BLOCK_PRIOR = 20    # block when pumpdata shows this many launches before this one
DEPLOYER_BONUS_UNDER = 5     # small confidence bump when the known prior-launch count is under this
M5_SPIKE_MAX = 50.0          # skip if up more than this % in 5 minutes
DROP_FROM_HIGH_MAX = 30.0    # skip if price is down this % or more vs 5m/15m/30m/1h ago

CREATOR_MAX_PCT = 3.0        # RugCheck: creator holding
INSIDER_TOTAL_MAX_PCT = 10.0 # all insider networks combined, % of supply
INSIDER_ONE_MAX_PCT = 10.0   # any single network
TOP_WALLET_MAX_PCT = 5.0     # biggest non-pool wallet. Hard block on every lane.
TOP10_MAX_PCT = 25.0         # top 10 non-pool wallets combined
LP_MIN_LOCKED_PCT = 90.0     # LP locked/burned, only enforced on non-PumpSwap AMMs
BUNDLE_TOP_N = 19            # how many top non-pool holders to look at
SAME_BALANCE_COUNT = 6       # 6+ holders within +-5% of each other = bundle
BUNDLE_SOLD_MAX_PCT = 20.0   # sold-down bundle may pass only under this live combined holding
SAME_BALANCE_TOL = 0.05
SAME_BALANCE_MAX_AGE_MIN = 7 * 24 * 60  # same-balance bundle only while the coin is under 7 days old
DIST_BUNDLE_COUNT = 12       # 12+ holders in a narrow band...
DIST_BUNDLE_MAX_RATIO = 2.0  # ...largest <= 2x smallest...
DIST_BUNDLE_EACH_UNDER = 1.0 # ...each under this % of supply

MAX_CANDIDATES = 90          # coins pulled per run (batch calls are cheap; ~60 is the minimum useful)
MAX_DEEP_CHECKS = 12         # RugCheck deep checks per run
MAX_POSTS = 1                # alerts per run
BLOCKED_CACHE_MIN = 180      # don't re-check hard-blocked coins for this long
SOFT_CACHE_MIN = 30          # ...or soft-failed / passed-but-not-posted coins
PREFAIL_CACHE_MIN = 10       # ...or coins that failed the cheap pre-filter
ALERTED_KEEP_DAYS = 14
RUN_BUDGET_SECONDS = 170     # stop optional work after this, inside the 3-minute scan cap
HTTP_TIMEOUT = 15            # no single HTTP call waits longer than this
# Recent search only goes back 7 days. Full-archive search is a different endpoint.
# start_time sits 10 minutes inside that cap so the server accepts it.
X_RECENT_SEARCH_DAYS = 7
X_LOOKBACK_MARGIN_MINUTES = 10
X_SLICE_MINUTES = 60         # one older hour per scan, rotating through the window
X_PAGES_PER_RUN = 2          # newest page + that hour. A scan does not walk the whole week.
X_MAX_RESULTS = 100          # recent search allows at most 100 posts per request
# Tweeted coins that have NOT run yet get relaxed momentum gates. Every holder,
# insider, bundle, authority, LP and RugCheck block still runs unchanged.
TWEET_LIMITS = dict(
    mc_min=8_000, mc_max=1_500_000, liq_min=7_000, liq_pct=0.10, age_min=3, age_max=0,
    vol_liq_ratio=0.15, min_sells=3, h1_min=-10.0, buy_sell=1.0, m5_spike=50.0, drop_max=30.0,
    h1_max=100.0, h6_max=250.0, h24_max=400.0,   # "has not run yet" gate
)
TWEET_MIN_UNIQUE_BUYERS_H1 = 20
# Views gate for the tweet lane only. Tweet age does not change it: a post from
# any time in the 7-day window needs the same bar. Holder, insider, bundle,
# authority, LP and RugCheck blocks still run, and TWEET_LIMITS still rejects a coin that already ran.
# Views are summed across every post that names the coin.
TWEET_VIEWS_MIN = 5_000             # summed impressions
TWEET_ENGAGE_MIN = 25               # likes + reposts when no post includes a view count
TWEET_BIG_FOLLOWERS = 50_000        # followers that skip the views gate
TWEET_VERIFIED_FOLLOWERS = 20_000   # verified authors skip the views gate at this follower count
TWEET_BIG_FRESH_MINUTES = 30        # big-account skip only while that post is under 30 min
# A post under this age from Elon, Trump, or a big account can skip the hasn't-run caps.
CATALYST_MAX_AGE_MIN = 30
# =================================================================================

# ======== DexScreener fallback (separate from the X scan above) ========
# Runs only after this many X scans in a row post nothing. Then it resets.
DEX_FALLBACK_ENABLED = True
DEX_FALLBACK_EMPTY_SCANS = 3
DEX_FALLBACK_CANDIDATES = 250
# Default scan set. Override with DEX_CHAINS=solana,bsc,base,ink (comma-separated).
# Robinhood stays out: RugCheck does not cover it, and GoPlus is wired for BSC/Base.
DEX_CHAINS = ("solana", "bsc", "base", "ink")
EVM_CHAINS = ("bsc", "base", "ink")
GOPLUS_CHAINS = ("bsc", "base")
EVM_LIQ_MIN = 20_000
# Patterns, not buy-now calls. Swap these when you want a new example set.
EXAMPLE_COINS = (
    {"chain": "solana", "ca": "NV2RYH954cTJ3ckFUpvfqaQXU4ARqqDH3562nFSpump"},
    {"chain": "robinhood", "ca": "0x9fae5c14252275bea63cb5bcaac9793cd87c1e18"},
    {"chain": "solana", "ca": "A5uLjxNRJEJeR7gUGYGJJePXkFC6Wijq7neJnh3s5AaL"},
    {"chain": "solana", "ca": "7jHGjfwer6d7eMjvPuHJdxpRxsQk7TDZ7BxVyHEFpump"},
)
# Quote tokens seen on those examples. X scan still allows only SOL and USDC on Solana.
WBTC_MINT = "3NZ9JMVBmGAqocybic2c7LQCJScmgsAZ6vQqTDzcqmJh"
ANT_MINT = "0xbbB6c29bCc3a1028A2B54310DF73F4F7A3bcB373"
USDG_MINT = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
WBNB_MINT = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
BSC_USDT = "0x55d398326f99059ff775485246999027b3197955"
BSC_USDC = "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d"
BSC_BUSD = "0xe9e7cea3dedca5984780bafc599bd69add087d56"
BASE_WETH = "0x4200000000000000000000000000000000000006"
BASE_USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
BASE_USDBC = "0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca"
BASE_USDT = "0xfde4c96c8593536e31f229ea8f37b2ada2699bb2"
INK_ETH = "0x0000000000000000000000000000000000000000"
INK_WETH = "0x4200000000000000000000000000000000000006"
INK_USDC = "0x2d270e6886d130d724215a266106e6832161eaed"
INK_USDT0 = "0x0200c29006150606b650577bbe7b6248f58470c1"
# Broad-scan gates. Market cap stays at 1.5M. Liquidity must be at least 10% of
# market cap, and 1h volume at least $10K. Rug-check ceilings match the early scan.
DEX_MC_MIN = 8_000
DEX_MC_MAX = 1_500_000
DEX_LIQ_MIN = 10_000  # lowered from 20K with the main lane; safety checks unchanged
DEX_LIQ_MIN_PCT_OF_MC = 0.10
DEX_AGE_MIN_MINUTES = 3
DEX_AGE_MAX_MINUTES = 0          # 0 = no maximum. The 24h cap is for early VIP calls only.
DEX_VOL_MIN = 10_000             # 1h volume, USD, on the broad fallback. Early calls use 0.5x liquidity.
DEX_HOLDERS_MIN = 0              # RugCheck holder count. 0 = no extra floor (X scan has none).
DEX_H1_CHANGE_MIN = 0.0
DEX_BUY_SELL_RATIO_MIN = 1.1
DEX_M5_SPIKE_MAX = 50.0
DEX_DROP_FROM_HIGH_MAX = 30.0
DEX_CREATOR_MAX_PCT = 3.0
DEX_INSIDER_TOTAL_MAX_PCT = 10.0
DEX_INSIDER_ONE_MAX_PCT = 10.0
DEX_TOP_WALLET_MAX_PCT = 5.0
DEX_TOP10_MAX_PCT = 25.0
DEX_LP_MIN_LOCKED_PCT = 90.0
# ========================================================================

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
DEX_QUOTES = {
    "solana": (SOL_MINT, USDC_MINT, WBTC_MINT),
    "robinhood": (ANT_MINT, USDG_MINT),
    "bsc": (WBNB_MINT, BSC_USDT, BSC_USDC, BSC_BUSD),
    "base": (BASE_WETH, BASE_USDC, BASE_USDBC, BASE_USDT),
    "ink": (INK_ETH, INK_WETH, INK_USDC, INK_USDT0),
}
CHAIN_LABELS = {"solana": "SOL", "bsc": "BSC", "base": "BASE", "ink": "INK"}
UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get("STATE_PATH") or os.path.join(HERE, "state.json")
DRY_RUN = os.environ.get("DRY_RUN", "") == "1"
X_HITS = {}          # mint -> source post url found on X this run
PAID_X = set()       # mints named by the paid TwitterAPI.io search this run
PAID_X_GROUPS = {}   # mint -> set of tweet ids that named it (paid search only)
PAID_LIQ_MIN = 10_000  # paid-Twitter coins still need this much liquidity so Devon can sell
X_META = {}          # mint -> handle, counts, and a short snippet from that post
X_CATALYSTS = []     # fresh Elon/Trump/big-account posts seen this run
X_REPUMP = set()     # already-alerted mints this run may post again, once per catalyst
PROFILE_IMAGES = {}  # mint -> https logo from DexScreener token profiles
FRESH_META = {}      # mint -> buyers, graduation, deployer fields from the free feeds
T0 = time.time()
SESSION = requests.Session()
SESSION.headers.update(UA)
STATS = {"http_calls": 0, "http_fail": 0}
X_SEARCH_FAILED = False
# Official X recent search and TwitterAPI.io stay off. There is no working free
# X search on this repo. Tweet requirements stay skipped while this is false.
X_SEARCH_ENABLED = False


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def over_budget():
    return time.time() - T0 > RUN_BUDGET_SECONDS


# ------------------------------------------------------------------ HTTP
def get_json(url, timeout=12, tries=3, params=None, headers=None):
    """GET with timeout, retry and backoff on 429/5xx. Returns (data, error_string)."""
    # NEVER call token-boosts/latest/v1 (it hangs).
    assert "token-boosts/latest" not in url
    timeout = min(timeout, HTTP_TIMEOUT)
    err = None
    for i in range(tries):
        if over_budget():
            return None, "time budget"
        try:
            STATS["http_calls"] += 1
            r = SESSION.get(url, timeout=timeout, params=params, headers=headers)
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                wait = 1.5 * (2 ** i)
                ra = r.headers.get("Retry-After")
                if ra and str(ra).isdigit():
                    wait = min(max(wait, int(ra)), HTTP_TIMEOUT)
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
            if i < tries - 1 and not over_budget():
                time.sleep(1.0 * (i + 1))
        except ValueError:
            err = "bad json"
            break
    STATS["http_fail"] += 1
    return None, err


# ------------------------------------------------------------------ state
_LIVE_STATE = None
_SAVING = False


def _read_state_file(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _recent(items, max_age, now):
    """Keep records young enough to matter. A bad record is dropped, not fatal."""
    if not isinstance(items, dict):
        return {}
    kept = {}
    for key, val in items.items():
        if not isinstance(val, dict):
            continue
        ts = val.get("ts")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            continue
        if now - ts < max_age:
            kept[key] = val
    return kept


def load_state():
    s = _read_state_file(STATE_PATH)
    if s is None:
        bak = _read_state_file(STATE_PATH + ".bak")
        if bak is not None:
            log("heartbeat: state.json unreadable, using backup")
            s = bak
        else:
            if os.path.exists(STATE_PATH):
                log("heartbeat: state.json unreadable, starting fresh")
            s = {}
    if not isinstance(s.get("alerted"), dict):
        s["alerted"] = {}
    if not isinstance(s.get("checked"), dict):
        s["checked"] = {}
    narratives.ensure_state(s)
    return s


def save_state(s):
    """Atomic replace. A crash mid-write leaves the previous state.json in place."""
    global _SAVING
    if _SAVING:
        return
    _SAVING = True
    try:
        now = time.time()
        s["alerted"] = _recent(s.get("alerted"), ALERTED_KEEP_DAYS * 86400, now)
        s["checked"] = _recent(s.get("checked"), 6 * 3600, now)
        if isinstance(s.get("call_log"), dict):
            s["call_log"] = _recent(s["call_log"], 40 * 86400, now)
        s["last_run"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE_PATH)
        try:
            shutil.copy2(STATE_PATH, STATE_PATH + ".bak")
        except OSError as exc:
            log("heartbeat: state backup skipped", type(exc).__name__)
    finally:
        _SAVING = False


def _persist_live(reason):
    """Stdout only. Never sends a Telegram message."""
    state = _LIVE_STATE
    if not isinstance(state, dict):
        return
    if DRY_RUN and not os.environ.get("STATE_PATH"):
        return
    try:
        save_state(state)
        log(f"heartbeat: state saved ({reason})")
    except Exception as exc:
        log("heartbeat: state save failed", type(exc).__name__)


def _on_signal(signum, _frame):
    log(f"heartbeat: signal {signum}")
    if _SAVING:
        return
    _persist_live("signal")
    raise SystemExit(0)


def recently_checked(state, ca):
    c = state["checked"].get(ca)
    if not c:
        return False
    ttl = {"hard": BLOCKED_CACHE_MIN, "soft": SOFT_CACHE_MIN, "prefail": PREFAIL_CACHE_MIN,
           "pass": SOFT_CACHE_MIN}.get(c.get("kind"), SOFT_CACHE_MIN)
    return time.time() - c["ts"] < ttl * 60


# ------------------------------------------------------------------ X / Twitter
_CA_RE = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")
_EVM_RE = re.compile(r"(?<![a-fA-F0-9])0x[a-fA-F0-9]{40}(?![a-fA-F0-9])")
_PUMP_RE = re.compile(r"pump\.fun/(?:coin/)?([1-9A-HJ-NP-Za-km-z]{32,44})", re.I)
_X_QUERY = ('("pump.fun" OR "dexscreener.com/solana" OR "dexscreener.com/bsc" OR "dexscreener.com/base" '
            'OR "dexscreener.com/ink" OR "CA:" OR "CA :" OR "contract:" OR "solscan.io/token" OR "bscscan.com/token" '
            'OR "basescan.org/token" OR "explorer.inkonchain.com/token" '
            'OR "photon-sol.tinyastro.io" OR "axiom.trade" OR "gmgn.ai/sol" OR "gmgn.ai/bsc" OR "gmgn.ai/base" '
            'OR "bullx.io" OR "birdeye.so" OR "pumpfun" OR "pancakeswap") -is:retweet')


def actions_warning(msg):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning::{msg}", flush=True)


def extract_cas(text):
    """Solana mints and EVM contracts pasted in a post. EVM addresses are lowercased."""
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
    for ca in _EVM_RE.findall(text):
        key = ca.lower()
        if valid_evm_ca(key) and key not in seen:
            seen.add(key)
            found.append(key)
    return found


def tweet_status_url(tweet):
    tid = str((tweet or {}).get("id") or "")
    if tid.isdigit():
        return f"https://x.com/i/web/status/{tid}"
    return ""


def _optional_num(container, *keys):
    """First present number, or None when every key is missing. Zero is a real value."""
    if not isinstance(container, dict):
        return None
    for key in keys:
        if key in container and container[key] is not None:
            return num(container[key])
    return None


def tweet_public_counts(tweet):
    """Views, likes, reposts from an X public_metrics object or an fxtwitter tweet. None means absent."""
    metrics = tweet.get("public_metrics") if isinstance(tweet.get("public_metrics"), dict) else {}
    views = _optional_num(metrics, "impression_count")
    if views is None:
        views = _optional_num(tweet, "views", "view_count", "viewCount", "impression_count")
    likes = _optional_num(metrics, "like_count")
    if likes is None:
        likes = _optional_num(tweet, "likes", "like_count", "likeCount")
    reposts = _optional_num(metrics, "retweet_count")
    if reposts is None:
        reposts = _optional_num(tweet, "retweets", "reposts", "retweet_count", "retweetCount")
    return views, likes, reposts


def tweet_author(tweet, users):
    """Author object from the X user expansion or an fxtwitter author embedded on the tweet."""
    users = users or {}
    raw = users.get(str((tweet or {}).get("author_id") or ""))
    author = {}
    if isinstance(raw, dict):
        author.update(raw)
    elif isinstance(raw, str) and raw:
        author["username"] = raw
    embedded = (tweet or {}).get("author") if isinstance((tweet or {}).get("author"), dict) else {}
    for key, val in embedded.items():
        if author.get(key) in (None, ""):
            author[key] = val
    if not author.get("username"):
        author["username"] = author.get("userName") or author.get("screen_name") or ""
    return author


def author_followers(author):
    if not isinstance(author, dict):
        return None
    metrics = author.get("public_metrics") if isinstance(author.get("public_metrics"), dict) else {}
    count = _optional_num(metrics, "followers_count")
    if count is None:
        count = _optional_num(author, "followers", "followers_count")
    return count


def _verified_label(value):
    return isinstance(value, str) and value.strip().lower() not in ("", "none", "unverified")


def author_verified(author):
    if not isinstance(author, dict):
        return False
    if author.get("verified") is True:
        return True
    if author.get("isBlueVerified") is True or author.get("isVerified") is True:
        return True
    if _verified_label(author.get("verified_type") or author.get("verifiedType")):
        return True
    ver = author.get("verification")
    if isinstance(ver, dict):
        if ver.get("verified") is True:
            return True
        if _verified_label(ver.get("verified_type")):
            return True
    return False


def author_is_big(author):
    """50k followers, or a verified author with 20k. Missing counts are not big."""
    followers = author_followers(author)
    if followers is None:
        return False
    if followers >= TWEET_BIG_FOLLOWERS:
        return True
    return author_verified(author) and followers >= TWEET_VERIFIED_FOLLOWERS


def tweet_age_minutes(tweet, now=None):
    """Age of an X created_at or an fxtwitter created_timestamp. None when the payload has neither."""
    now = now or datetime.now(timezone.utc)
    ts = (tweet or {}).get("created_timestamp")
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        seconds = float(ts) / 1000.0 if ts > 10_000_000_000 else float(ts)
        return max(0.0, (now.timestamp() - seconds) / 60.0)
    raw = (tweet or {}).get("created_at") or (tweet or {}).get("createdAt")
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        try:
            ts = twitterapi_client.parse_created(raw)
        except Exception:
            ts = None
        if ts is None:
            return None
        return max(0.0, (now.timestamp() - ts) / 60.0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0.0, (now - dt).total_seconds() / 60.0)


def tweet_views_required(_age_min=None):
    """Impressions the coin must have. Tweet age does not lower or raise this bar."""
    return float(TWEET_VIEWS_MIN)


def tweet_engage_required(_age_min=None):
    """Likes + reposts when no post has a view count. Tweet age does not change this bar."""
    return float(TWEET_ENGAGE_MIN)


def _tweet_record(tweet, users):
    parts = [tweet.get("text") or ""]
    for u in (tweet.get("entities") or {}).get("urls") or []:
        if isinstance(u, dict):
            parts.append(u.get("expanded_url") or "")
            parts.append(u.get("unwound_url") or "")
    views, likes, reposts = tweet_public_counts(tweet)
    author = tweet_author(tweet, users)
    age = tweet_age_minutes(tweet)
    return {
        "cas": extract_cas("\n".join(parts)),
        "url": tweet_status_url(tweet),
        "views": views,
        "likes": likes,
        "reposts": reposts,
        "age": age,
        "author": author,
        "handle": str(author.get("username") or author.get("screen_name") or ""),
        "text": (tweet.get("text") or "")[:180],
        "big_fresh": author_is_big(author) and age is not None and age < TWEET_BIG_FRESH_MINUTES,
    }


def tweet_traction_ok(records):
    """Views gate. A fresh post from a big account passes even when views and likes are still low."""
    if any(r["big_fresh"] for r in records):
        return True
    views = [r["views"] for r in records if r["views"] is not None]
    if views:
        return sum(views) >= tweet_views_required()
    engage = 0.0
    saw = False
    for r in records:
        if r["likes"] is not None:
            engage += r["likes"]
            saw = True
        if r["reposts"] is not None:
            engage += r["reposts"]
            saw = True
    if not saw:
        return False
    return engage >= tweet_engage_required()


def _watch_tools():
    """Watcher keyword and name matchers. Imported lazily so a missing module cannot boot the scan."""
    wdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watcher")
    if wdir not in sys.path:
        sys.path.insert(0, wdir)
    import keywords as watch_keywords
    import dex as watch_dex
    return watch_keywords, watch_dex


def _named_account(handle):
    blob = str(handle or "").lower().lstrip("@")
    if "elon" in blob:
        return "Elon"
    if "trump" in blob:
        return "Trump"
    return ""


def _repump_header(who):
    try:
        keywords, _dex = _watch_tools()
        return keywords.repump_header(who)
    except Exception:
        name = str(who or "").strip().lstrip("@") or "A big account"
        return f"🔁 RE-PUMP — {name} posted"


def text_matches_coin(text, ca, sym, name):
    """True when the post names this mint, its $ticker, or its name. Uses the watcher matchers."""
    blob = text or ""
    if ca and (ca in blob or (valid_evm_ca(ca) and ca.lower() in blob.lower())):
        return True
    try:
        keywords, dex = _watch_tools()
    except Exception:
        return False
    pair = {"baseToken": {"symbol": sym or "", "name": name or "", "address": ca or ""}}
    for kw in keywords.extract_keywords(blob):
        if dex.matches_keyword(pair, kw):
            return True
    return False


def _note_catalyst(rec):
    """Remember a fresh Elon, Trump, or big-account post. Views are not required for the catalyst itself."""
    age = rec.get("age")
    handle = rec.get("handle") or ""
    if age is None or age >= CATALYST_MAX_AGE_MIN:
        return
    if not (_named_account(handle) or author_is_big(rec.get("author") or {})):
        return
    url = rec.get("url") or ""
    cid = url or (handle + ":" + (rec.get("text") or "")[:80])
    if any(item.get("id") == cid for item in X_CATALYSTS):
        return
    label = _named_account(handle) or handle or "A big account"
    X_CATALYSTS.append({
        "id": cid,
        "url": url,
        "handle": handle,
        "text": rec.get("text") or "",
        "age": age,
        "label": label,
        "header": _repump_header(label),
        "cas": list(rec.get("cas") or []),
    })


def catalyst_for(ca, sym="", name=""):
    """Newest qualifying post under 30 minutes that names this coin. None when there isn't one."""
    best = None
    for post in X_CATALYSTS:
        if ca and ca in (post.get("cas") or []):
            matched = True
        else:
            matched = text_matches_coin(post.get("text") or "", ca, sym, name)
        if not matched:
            continue
        if best is None or post["age"] < best["age"]:
            best = post
    return best


def paid_copycat_map(pairs):
    """Paid-Twitter mints that are copycats: mint -> symbol of the main coin from the same tweet.

    When several paid-Twitter mints were named by the same tweet, only the main one stays:
    the mint with the highest 1h volume, then liquidity. Judged on every paid mint with pair
    data, so a copycat is not promoted just because the main coin failed another check.
    """
    paid = [ca for ca in PAID_X if isinstance((pairs or {}).get(ca), dict)]
    if len(paid) < 2:
        return {}
    parent = {ca: ca for ca in paid}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    by_tweet = {}
    for ca in paid:
        for tid in PAID_X_GROUPS.get(ca) or ():
            other = by_tweet.setdefault(tid, ca)
            parent[find(ca)] = find(other)
    groups = {}
    for ca in paid:
        groups.setdefault(find(ca), []).append(ca)

    def strength(ca):
        p = pairs.get(ca) or {}
        vol = num((p.get("volume") or {}).get("h1"))
        liq = num((p.get("liquidity") or {}).get("usd"))
        return (vol, liq)

    out = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        best = max(members, key=strength)
        best_sym = ((pairs.get(best) or {}).get("baseToken") or {}).get("symbol") or best[:6]
        for ca in members:
            if ca != best:
                out[ca] = best_sym
    return out


def tweet_limits_for(ca, sym="", name=""):
    """Tweet-lane gates. A fresh catalyst drops only the hasn't-run caps and requires 5m buys >= sells."""
    cat = catalyst_for(ca, sym, name)
    if ca not in X_HITS and ca not in X_REPUMP and ca not in PAID_X:
        return None, cat
    limits = dict(TWEET_LIMITS)
    if ca in PAID_X:
        # Paid TwitterAPI.io match: skip the age / MC-band / buy-speed / volume windows.
        # Keep a $10K liquidity floor and the "hasn't run yet" caps (unless a fresh catalyst).
        limits.update(paid=True, liq_min=PAID_LIQ_MIN, liq_pct=0, vol_liq_ratio=0)
    if cat:
        limits["h1_max"] = None
        limits["h6_max"] = None
        limits["h24_max"] = None
        limits["m5_buys_lead"] = True
    return limits, cat


def attach_repumps(state):
    """Already-alerted mints a new catalyst can post once. Hard safety blocks stay skipped."""
    X_REPUMP.clear()
    found = []
    for ca, rec in (state.get("alerted") or {}).items():
        if not isinstance(rec, dict) or not valid_scan_ca(ca):
            continue
        checked = (state.get("checked") or {}).get(ca) or {}
        if checked.get("kind") == "hard" and recently_checked(state, ca):
            continue
        cat = catalyst_for(ca, rec.get("sym") or "", rec.get("name") or "")
        if not cat or cat["id"] in (rec.get("catalyst_ids") or []):
            continue
        X_REPUMP.add(ca)
        if cat.get("url"):
            X_HITS.setdefault(ca, cat["url"])
        found.append(ca)
    return found


def mints_from_tweets(tweets, users=None, paid=False):
    """Fill X_HITS with posts that clear the traction gate. Returns mints in first-seen order.

    paid=True marks the mints as found by the paid TwitterAPI.io search and remembers
    which tweet named each mint, so copycats of the same tweet can be dropped later.
    The views / big-account traction gate is the same for paid and free posts.
    """
    grouped = {}
    order = []
    seen_ids = set()
    for tweet in tweets or []:
        if not isinstance(tweet, dict):
            continue
        tid = str(tweet.get("id") or "")
        if tid:
            if tid in seen_ids:
                continue
            seen_ids.add(tid)
        rec = _tweet_record(tweet, users)
        _note_catalyst(rec)
        for ca in rec["cas"]:
            bucket = grouped.get(ca)
            if bucket is None:
                grouped[ca] = bucket = []
                order.append(ca)
            bucket.append(rec)
    out = []
    for ca in order:
        recs = grouped[ca]
        if not tweet_traction_ok(recs):
            continue
        if paid:
            key = normalize_ca(ca)
            PAID_X.add(key)
            ids = PAID_X_GROUPS.setdefault(key, set())
            for r in recs:
                ids.add(r["url"] or ("text:" + r["text"]))
        primary = max(recs, key=lambda r: (
            1 if r["big_fresh"] else 0,
            r["views"] if r["views"] is not None else -1,
            1 if r["url"] else 0,
        ))
        if primary["url"]:
            X_HITS[ca] = primary["url"]
        view_vals = [r["views"] for r in recs if r["views"] is not None]
        followers = [n for n in (author_followers(r["author"]) for r in recs) if n is not None]
        X_META[ca] = {
            "handle": primary["handle"],
            "likes": sum(r["likes"] or 0 for r in recs),
            "reposts": sum(r["reposts"] or 0 for r in recs),
            "views": sum(view_vals) if view_vals else None,
            "text": primary["text"],
            "followers": max(followers) if followers else None,
            "verified": any(author_verified(r["author"]) for r in recs),
        }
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


def x_window(now=None):
    """Oldest and newest timestamps recent search will accept. end is 30s before now."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    end_cap = now - timedelta(seconds=30)
    start = end_cap - timedelta(days=X_RECENT_SEARCH_DAYS) + timedelta(minutes=X_LOOKBACK_MARGIN_MINUTES)
    return start, end_cap


def x_slices(now=None):
    """Hour-long slices covering the recent-search window, oldest first."""
    start, end_cap = x_window(now)
    step = timedelta(minutes=X_SLICE_MINUTES)
    slices = []
    cursor = start
    while cursor < end_cap:
        nxt = min(cursor + step, end_cap)
        if nxt > cursor:
            slices.append((cursor, nxt))
        cursor = nxt
    return slices


def x_backfill_slice(state, now=None):
    """Next older hour to read. The index is saved on state and wraps after the window."""
    slices = x_slices(now)
    if not slices or not isinstance(state, dict):
        return None
    try:
        idx = int(state.get("x_slice") or 0)
    except (TypeError, ValueError):
        idx = 0
    idx = idx % len(slices)
    chosen = slices[idx]
    state["x_slice"] = (idx + 1) % len(slices)
    return chosen


def _x_stamp(dt):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def x_search_params(start, end=None):
    """One recent-search page. end is omitted for the newest page. No pagination token here."""
    params = {
        "query": _X_QUERY,
        "max_results": X_MAX_RESULTS,
        "start_time": _x_stamp(start),
        "tweet.fields": "created_at,entities,public_metrics,author_id",
        "expansions": "author_id",
        "user.fields": "username,public_metrics,verified,verified_type",
    }
    if end is not None:
        params["end_time"] = _x_stamp(end)
    return params


def _x_user_map(data):
    users = {}
    for user in (data.get("includes") or {}).get("users") or []:
        if isinstance(user, dict) and user.get("id"):
            users[str(user["id"])] = user
    return users


def _twitterapi_ca_tweets(state):
    """TwitterAPI.io Latest search plus key accounts. None means fall back."""
    if not twitterapi_client.key_configured():
        twitterapi_client.warn(log, twitterapi_client.paid_skip_reason())
        return None
    tweets, err, fallback = twitterapi_client.search_tweets(
        _X_QUERY, pages=twitterapi_client.pages_per_query(), printer=log,
    )
    if fallback or tweets is None:
        twitterapi_client.warn(
            log,
            f"TwitterAPI.io unavailable ({twitterapi_client.redact(err)}); falling back to free X/DexScreener paths",
        )
        return None
    extra, _aerr, _afallback = twitterapi_client.fetch_key_accounts(state, printer=log)
    if extra:
        tweets = list(tweets) + list(extra)
    users = twitterapi_client.users_from_tweets(tweets)
    log(f"TwitterAPI.io search: {len(tweets)} posts, lookback {twitterapi_client.lookback_minutes()}m")
    return tweets, users


def x_hook(_sources, state=None):
    """Search recent X posts and return Solana mints mentioned in them.

    TwitterAPI.io is tried first when TWITTERAPI_IO_KEY is set. On a missing key
    or a paid-API failure the official X recent-search path still runs when a
    bearer token exists. DexScreener and GeckoTerminal lists are unchanged.
    Two official requests at most: the newest page in the 7-day window, then one older hour.
    Later scans walk the rest of the window. Alerted coins are skipped by the caller.
    """
    global X_SEARCH_FAILED
    X_SEARCH_FAILED = False
    if not X_SEARCH_ENABLED:
        log("X scan skipped: X_SEARCH_ENABLED is off")
        return []
    paid = None
    try:
        paid = _twitterapi_ca_tweets(state)
    except Exception as exc:
        log("TwitterAPI.io error:", type(exc).__name__)
        twitterapi_client.warn(log, "TwitterAPI.io unavailable (error); falling back to free X/DexScreener paths")
        paid = None
    if paid is not None:
        tweets, users = paid
        mints = mints_from_tweets(tweets, users, paid=True)
        log(f"X search: {len(tweets)} posts, TwitterAPI.io, {len(mints)} contract addresses")
        return mints
    token, err = x_credentials()
    if not token:
        if err == "missing":
            log("X scan skipped: set secret X_BEARER_TOKEN, or both X_API_KEY and X_API_SECRET")
            actions_warning("X scan skipped because X_BEARER_TOKEN is not set")
        else:
            log("X scan: could not exchange the API key for a bearer token:", err)
            actions_warning("X scan failed to get a bearer token from X_API_KEY")
        X_SEARCH_FAILED = True
        return []
    now = datetime.now(timezone.utc)
    start, _end_cap = x_window(now)
    data, err = x_get(
        "https://api.x.com/2/tweets/search/recent",
        token,
        x_search_params(start),
    )
    if not isinstance(data, dict):
        log("X search failed:", err)
        if err and ("401" in err or "403" in err or "402" in err):
            log("Recent search needs an X app whose plan includes search. A write-only free app cannot read posts.")
        actions_warning("X search failed")
        X_SEARCH_FAILED = True
        return []
    tweets = [t for t in (data.get("data") or []) if isinstance(t, dict)]
    users = _x_user_map(data)
    pages = 1
    if isinstance(state, dict) and X_PAGES_PER_RUN >= 2 and not over_budget():
        window = x_backfill_slice(state, now)
        if window:
            data2, err2 = x_get(
                "https://api.x.com/2/tweets/search/recent",
                token,
                x_search_params(window[0], window[1]),
            )
            if isinstance(data2, dict):
                tweets.extend(t for t in (data2.get("data") or []) if isinstance(t, dict))
                users.update(_x_user_map(data2))
                pages = 2
            else:
                log("X backfill failed:", err2)
    mints = mints_from_tweets(tweets, users)
    log(f"X search: {len(tweets)} posts, {pages} pages, {len(mints)} contract addresses, lookback {X_RECENT_SEARCH_DAYS}d")
    return mints


# ------------------------------------------------------------------ candidates
def valid_ca(s):
    return isinstance(s, str) and 32 <= len(s) <= 44 and re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]+", s) is not None \
        and s not in (SOL_MINT, USDC_MINT)


def valid_evm_ca(s):
    return isinstance(s, str) and re.fullmatch(r"0x[a-fA-F0-9]{40}", s) is not None


def normalize_ca(s):
    if valid_evm_ca(s):
        return s.lower()
    return s


def valid_scan_ca(s):
    return valid_ca(s) or valid_evm_ca(s)


def ca_key(s):
    return normalize_ca(s) if isinstance(s, str) else s


def scan_chains():
    """Chains this run will scan. Env DEX_CHAINS overrides the default tuple."""
    raw = os.environ.get("DEX_CHAINS", "").strip()
    allowed = ("solana", "bsc", "base", "ink")
    if raw:
        parsed = tuple(part.strip().lower() for part in raw.split(",") if part.strip())
        chosen = tuple(chain for chain in parsed if chain in allowed)
        if chosen:
            return chosen
    return DEX_CHAINS


def chain_label(chain):
    key = str(chain or "solana").lower()
    return CHAIN_LABELS.get(key, key.upper() or "SOL")


def quotes_for_chain(chain):
    key = str(chain or "solana").lower()
    if key == "solana":
        return (SOL_MINT, USDC_MINT)
    return DEX_QUOTES.get(key) or (SOL_MINT, USDC_MINT)


def gecko_network(chain):
    key = str(chain or "solana").lower()
    return key if key in ("solana", "bsc", "base", "ink") else "solana"


GECKO_HEADERS = {"Accept": "application/json;version=20230302"}
GECKO_SLEEP = 2.5          # free tier is about 30 calls/minute; stay under it
FRESH_GECKO_BUDGET = 75    # leave the rest of the run for pair lookups and rug checks
GECKO_PUMPSWAP_PAGES = 10  # 20 pools a page, so about 200 PumpSwap pools
GECKO_NEW_PAGES = 10       # new_pools has no PumpSwap-only route; filter while paging
GECKO_TRENDING_PAGES = 2
FRESH_PULL_CAP = 400       # mints sent to the pair lookup after the free feeds


def _merge_fresh(ca, **fields):
    meta = FRESH_META.setdefault(ca, {})
    src = fields.pop("source", None)
    if src:
        have = meta.setdefault("sources", [])
        if src not in have:
            have.append(src)
    new_buyers = fields.get("buyers")
    if new_buyers is not None and (meta.get("buyers") is None or num(new_buyers) >= num(meta.get("buyers"))):
        meta["buyers"] = num(new_buyers)
        if fields.get("buys") is not None:
            meta["buys"] = num(fields.get("buys"))
    for key, val in fields.items():
        if key in ("buyers", "buys") or val is None:
            continue
        if key == "same_second":
            if meta.get(key) is True:
                continue
            if val is True or meta.get(key) is None:
                meta[key] = val
            continue
        if meta.get(key) is None:
            meta[key] = val


def _pool_mint(pool, only_dex, chain="solana"):
    rel = pool.get("relationships") or {}
    dex = ((rel.get("dex") or {}).get("data") or {}).get("id")
    if only_dex and dex != only_dex:
        return None
    base = ((rel.get("base_token") or {}).get("data") or {}).get("id") or ""
    if not isinstance(base, str) or "_" not in base:
        return None
    mint = normalize_ca(base.split("_", 1)[1])
    if chain == "solana":
        if not valid_ca(mint):
            return None
    elif not valid_evm_ca(mint):
        return None
    tx = ((pool.get("attributes") or {}).get("transactions") or {}).get("h1") or {}
    buyers = tx.get("buyers")
    buys = tx.get("buys")
    return mint, buyers, buys


def _gecko_get(url):
    """One GeckoTerminal GET. No retry loop here; the pager waits and tries the same page again."""
    if over_budget():
        return None, "time budget"
    try:
        STATS["http_calls"] += 1
        r = SESSION.get(url, timeout=HTTP_TIMEOUT, headers=GECKO_HEADERS)
    except requests.RequestException as exc:
        STATS["http_fail"] += 1
        log(f"gecko request failed ({type(exc).__name__}); continuing")
        return None, type(exc).__name__
    if r.status_code == 429:
        STATS["http_fail"] += 1
        return None, "HTTP 429"
    if r.status_code != 200:
        STATS["http_fail"] += 1
        return None, f"HTTP {r.status_code}"
    try:
        return r.json(), None
    except ValueError:
        STATS["http_fail"] += 1
        return None, "bad json"


def _gecko_pages(url_for_page, pages, only_dex, label, chain="solana"):
    """Page a GeckoTerminal list. On 429, wait and retry that page. Two stalls ends the list."""
    found = []
    page = 1
    waits = 0
    while page <= pages:
        if over_budget() or time.time() - T0 > FRESH_GECKO_BUDGET:
            log(f"{label}: time budget, stopped before page {page} with {len(found)} pools")
            break
        if page > 1 or found or waits:
            time.sleep(GECKO_SLEEP)
        d, e = _gecko_get(url_for_page(page))
        if e == "HTTP 429":
            waits += 1
            if waits > 1:
                log(f"{label}: rate limit again; keeping {len(found)} pools")
                break
            if over_budget():
                log(f"{label}: time budget during rate limit; keeping {len(found)} pools")
                break
            log(f"{label} page {page} rate limited; waiting 12s")
            time.sleep(12)
            continue
        if not isinstance(d, dict):
            log(f"{label} page {page} failed ({e or 'no data'}); keeping earlier pages")
            break
        rows = d.get("data") or []
        if not isinstance(rows, list) or not rows:
            break
        for pool in rows:
            if not isinstance(pool, dict):
                continue
            parsed = _pool_mint(pool, only_dex, chain)
            if not parsed:
                continue
            mint, buyers, buys = parsed
            found.append(mint)
            _merge_fresh(mint, source=label, chain=chain, buyers=None if buyers is None else num(buyers),
                         buys=None if buys is None else num(buys))
        page += 1
        if len(rows) < 20:
            break
    return found


def _dex_feed(url, label):
    d, e = get_json(url, timeout=HTTP_TIMEOUT, tries=2)
    if not isinstance(d, list):
        log(f"{label} failed ({e or 'no data'}); continuing")
        return [], e or "fail"
    mints = []
    for row in d:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chainId") or "").lower()
        if chain not in scan_chains():
            continue
        addr = normalize_ca(row.get("tokenAddress"))
        if not valid_for_chain(addr, chain):
            continue
        mints.append(addr)
        _merge_fresh(addr, source=label, chain=chain)
        icon = row.get("icon")
        if isinstance(icon, str) and icon.startswith("https://"):
            PROFILE_IMAGES[addr] = icon
    return mints, None


def _as_bool(val):
    if val in (True, 1, "1", "true", "True"):
        return True
    if val in (False, 0, "0", "false", "False"):
        return False
    return None


def _as_int(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _pumpdata_rows(payload):
    """Daily file is columns + row arrays. since.json is a list of objects. Either can fail open."""
    if not isinstance(payload, dict):
        return []
    rows = payload.get("graduations")
    if not isinstance(rows, list):
        return []
    cols = payload.get("columns")
    out = []
    if isinstance(cols, list) and rows and isinstance(rows[0], list):
        idx = {name: i for i, name in enumerate(cols)}

        def col(row, name):
            i = idx.get(name)
            if i is None or i >= len(row):
                return None
            return row[i]

        for row in rows:
            if isinstance(row, list):
                out.append({
                    "mint": col(row, "mint"),
                    "graduated_at": col(row, "graduated_at"),
                    "graduated_after_s": col(row, "graduated_after_s"),
                    "same_second": col(row, "same_second"),
                    "deployer_prior": col(row, "deployer_launches_before"),
                    "early_buyer_share": col(row, "bundle_supply_share"),
                    "top_buyer_share": col(row, "top_buyer_share"),
                })
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append({
            "mint": row.get("mint"),
            "graduated_at": row.get("ts") or row.get("graduated_at"),
            "graduated_after_s": row.get("graduated_after_s"),
            "same_second": row.get("same_second"),
            "deployer_prior": row.get("deployer_launches_before"),
            "early_buyer_share": row.get("bundle_supply_share") or row.get("early_buyer_share"),
            "top_buyer_share": row.get("top_buyer_share"),
        })
    return out


def _collect_pumpdata():
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    urls = [
        f"https://pumpdata.fun/graduations/{day}.json",
        "https://pumpdata.fun/graduations/since.json",
    ]
    parsed = []
    errors = []
    for url in urls:
        d, e = get_json(url, timeout=HTTP_TIMEOUT, tries=2)
        rows = _pumpdata_rows(d)
        if not rows:
            errors.append(e or "empty")
            log(f"pumpdata failed ({e or 'empty'}) {url}; continuing")
            continue
        parsed.extend(rows)
    if not parsed:
        return [], "fail " + ",".join(errors)
    parsed.sort(key=lambda row: num(row.get("graduated_at")), reverse=True)
    mints = []
    seen = set()
    for row in parsed:
        mint = row.get("mint")
        if not valid_ca(mint):
            continue
        early = row.get("early_buyer_share")
        if early is None:
            early = row.get("top_buyer_share")
        _merge_fresh(
            mint, source="pumpdata",
            same_second=_as_bool(row.get("same_second")),
            deployer_prior=_as_int(row.get("deployer_prior")),
            early_buyer_share=None if early is None else num(early),
            graduated_after_s=_as_int(row.get("graduated_after_s")),
        )
        if mint not in seen:
            seen.add(mint)
            mints.append(mint)
    return mints, None


def graduation_block(meta):
    """None when the coin is fine or the feed has no opinion. A string when it should be skipped."""
    if not meta:
        return None
    if meta.get("same_second") is True:
        return "same-second graduation"
    prior = meta.get("deployer_prior")
    if isinstance(prior, int) and not isinstance(prior, bool) and prior >= DEPLOYER_BLOCK_PRIOR:
        return f"deployer {prior} prior launches"
    return None


def unique_buyer_reason(ca):
    """None when GeckoTerminal didn't report buyers (don't invent a pass or a fail)."""
    meta = FRESH_META.get(ca) or {}
    if meta.get("buyers") is None:
        return None
    buyers = num(meta.get("buyers"))
    buys = num(meta.get("buys"))
    min_buyers = TWEET_MIN_UNIQUE_BUYERS_H1 if ca in X_HITS else MIN_UNIQUE_BUYERS_H1
    if ca in PAID_X:
        min_buyers = 0
    if buyers < min_buyers:
        return f"unique buyers {buyers:.0f}/h < {min_buyers}"
    if buys / buyers > MAX_BUYS_PER_BUYER:
        return f"{buys / buyers:.1f} buys per unique buyer > {MAX_BUYS_PER_BUYER}"
    return None


def enrich_unique_buyers(survivors):
    """One pool lookup each for survivors the list calls didn't already describe. Failures are logged and skipped."""
    missing = [m for m in survivors if (FRESH_META.get(m["ca"]) or {}).get("buyers") is None and m.get("pair")]
    for m in missing:
        if over_budget():
            log("time budget, skipping remaining unique-buyer lookups")
            break
        network = gecko_network(m.get("chain"))
        d, e = get_json(
            f"https://api.geckoterminal.com/api/v2/networks/{network}/pools/{m['pair']}",
            timeout=15, tries=2, headers=GECKO_HEADERS,
        )
        time.sleep(GECKO_SLEEP)
        attrs = {}
        if isinstance(d, dict):
            data = d.get("data")
            if isinstance(data, dict):
                attrs = data.get("attributes") or {}
            elif isinstance(data, list) and data and isinstance(data[0], dict):
                attrs = data[0].get("attributes") or {}
        tx = (attrs.get("transactions") or {}).get("h1") or {}
        if tx.get("buyers") is None:
            log(f"unique buyers unavailable for {m['sym']} ({e or 'no buyers field'}); not blocking")
            continue
        _merge_fresh(m["ca"], source="gecko_pool", buyers=num(tx.get("buyers")), buys=num(tx.get("buys")))


def pull_candidates(state):
    """Fresh free feeds every run, plus the X search when a key is set. Returns (mints, report)."""
    global X_SEARCH_FAILED
    sources = {}
    report = {}
    X_HITS.clear()
    X_META.clear()
    PAID_X.clear()
    PAID_X_GROUPS.clear()
    X_CATALYSTS.clear()
    X_REPUMP.clear()
    PROFILE_IMAGES.clear()
    FRESH_META.clear()

    def pumpswap_url(page):
        return f"https://api.geckoterminal.com/api/v2/networks/solana/dexes/pumpswap/pools?page={page}"

    def new_url(page):
        return f"https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page={page}"

    def trend_url(page):
        return f"https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?duration=5m&page={page}"

    # Trending first so a PumpSwap rate limit cannot skip it. Each list stops if the limit persists.
    try:
        sources["gecko_trending_5m"] = _gecko_pages(trend_url, GECKO_TRENDING_PAGES, None, "gecko_trending_5m")
    except Exception as e:
        log("gecko trending error:", type(e).__name__)
        sources["gecko_trending_5m"] = []
    try:
        sources["gecko_pumpswap"] = _gecko_pages(pumpswap_url, GECKO_PUMPSWAP_PAGES, None, "gecko_pumpswap")
    except Exception as e:
        log("gecko pumpswap error:", type(e).__name__)
        sources["gecko_pumpswap"] = []
    try:
        sources["gecko_new_pools"] = _gecko_pages(new_url, GECKO_NEW_PAGES, "pumpswap", "gecko_new_pools")
    except Exception as e:
        log("gecko new pools error:", type(e).__name__)
        sources["gecko_new_pools"] = []

    # BSC / Base / Ink: one trending page and one new-pool page each, so the 5-minute budget still holds.
    for chain in scan_chains():
        if chain not in EVM_CHAINS:
            continue
        trend_label = f"gecko_trending_{chain}"
        new_label = f"gecko_new_{chain}"

        def _trend(page, network=chain):
            return f"https://api.geckoterminal.com/api/v2/networks/{network}/trending_pools?duration=5m&page={page}"

        def _new(page, network=chain):
            return f"https://api.geckoterminal.com/api/v2/networks/{network}/new_pools?page={page}"

        try:
            sources[trend_label] = _gecko_pages(_trend, 1, None, trend_label, chain)
        except Exception as e:
            log(f"{trend_label} error:", type(e).__name__)
            sources[trend_label] = []
        try:
            sources[new_label] = _gecko_pages(_new, 1, None, new_label, chain)
        except Exception as e:
            log(f"{new_label} error:", type(e).__name__)
            sources[new_label] = []
        report[trend_label] = str(len(sources.get(trend_label) or []))
        report[new_label] = str(len(sources.get(new_label) or []))

    for label, url in (
        ("dex_takeovers", "https://api.dexscreener.com/community-takeovers/latest/v1"),
        ("dex_profiles", "https://api.dexscreener.com/token-profiles/latest/v1"),
        ("dex_boosts", "https://api.dexscreener.com/token-boosts/top/v1"),
    ):
        try:
            mints, err = _dex_feed(url, label)
        except Exception as e:
            log(f"{label} error:", type(e).__name__)
            mints, err = [], type(e).__name__
        sources[label] = mints
        report[label] = str(len(mints)) if not err else f"fail {err}"

    try:
        mints, err = _collect_pumpdata()
    except Exception as e:
        log("pumpdata error:", type(e).__name__)
        mints, err = [], type(e).__name__
    sources["pumpdata"] = mints
    report["pumpdata"] = str(len(mints)) if not err else f"fail {err}"

    # Official X search and TwitterAPI.io stay off unless X_SEARCH_ENABLED is true.
    try:
        sources["x_hook"] = x_hook(sources, state)
    except Exception as e:
        log("X scan error:", type(e).__name__)
        sources["x_hook"] = []
        if X_SEARCH_ENABLED:
            X_SEARCH_FAILED = True
    report["x_hook"] = str(len(sources.get("x_hook") or []))
    for name in ("gecko_pumpswap", "gecko_new_pools", "gecko_trending_5m"):
        report[name] = str(len(sources.get(name) or []))
    sources["repump"] = attach_repumps(state)
    report["repump"] = str(len(sources["repump"]))
    narrative_mints = [normalize_ca(ca) for ca in (state.get("narrative_mints") or []) if valid_scan_ca(ca)]
    sources["narrative"] = narrative_mints
    report["narrative"] = str(len(narrative_mints))
    tracked_mints = []
    for ca, rec in (state.get("tracked") or {}).items():
        key = normalize_ca(ca)
        if valid_scan_ca(key) and isinstance(rec, dict) and key not in (state.get("alerted") or {}) and ca not in (state.get("alerted") or {}):
            tracked_mints.append(key)
    sources["tracked"] = tracked_mints[:40]
    report["tracked"] = str(len(sources["tracked"]))

    order = [
        "repump", "narrative", "x_hook",
        "gecko_pumpswap", "gecko_new_pools", "gecko_trending_5m",
        "gecko_trending_bsc", "gecko_new_bsc", "gecko_trending_base", "gecko_new_base",
        "gecko_trending_ink", "gecko_new_ink",
        "dex_takeovers", "dex_boosts", "pumpdata", "dex_profiles", "tracked",
    ]
    out, seen = [], set()
    queues = [list(sources.get(n, [])) for n in order]
    skipped_cached = blocked_same = blocked_dev = 0
    while any(queues) and len(out) < FRESH_PULL_CAP:
        for q in queues:
            while q:
                ca = normalize_ca(q.pop(0))
                if not valid_scan_ca(ca) or ca in seen:
                    continue
                seen.add(ca)
                why = graduation_block(FRESH_META.get(ca))
                if why:
                    if why.startswith("same-second"):
                        blocked_same += 1
                    else:
                        blocked_dev += 1
                    continue
                checked = (state.get("checked") or {}).get(ca) or {}
                hard = checked.get("kind") == "hard" and recently_checked(state, ca)
                # Do not reuse `seen` here. It is the dedupe set; a bool breaks the next mint.
                already = ca in state["alerted"] or recently_checked(state, ca)
                try:
                    import brag_block
                    if brag_block.blocked(state, ca):
                        already = True
                except Exception:
                    pass
                if ca in PAID_X and checked.get("kind") in ("prefail", "soft") and ca not in state["alerted"]:
                    # Paid-Twitter coins are judged fresh each run; hard safety blocks still hold.
                    already = False
                if hard or (already and ca not in X_REPUMP):
                    skipped_cached += 1
                    continue
                out.append(ca)
                break
            if len(out) >= FRESH_PULL_CAP:
                break
    report["_dedup_total"] = len(seen)
    report["_skipped_cached_or_alerted"] = skipped_cached
    report["_blocked_same_second"] = blocked_same
    report["_blocked_deployer"] = blocked_dev
    report["_to_prefilter"] = len(out)
    return out, report


# ------------------------------------------------------------------ pre-filter
def _quote_ok(chain, quote):
    quotes = quotes_for_chain(chain)
    if not quote:
        return False
    if quote in quotes:
        return True
    low = str(quote).lower()
    return low in {str(item).lower() for item in quotes}


def fetch_pairs(cas):
    """Best (highest liquidity) pair per mint via DexScreener batch endpoint (30 per call)."""
    best = {}
    grouped = {"solana": [], "bsc": [], "base": [], "ink": []}
    for ca in cas or []:
        key = normalize_ca(ca)
        meta_chain = str((FRESH_META.get(key) or {}).get("chain") or "").lower()
        if valid_ca(key):
            grouped["solana"].append(key)
        elif valid_evm_ca(key):
            if meta_chain in EVM_CHAINS:
                grouped[meta_chain].append(key)
            else:
                for chain in scan_chains():
                    if chain in EVM_CHAINS:
                        grouped[chain].append(key)
    for chain, addrs in grouped.items():
        if chain not in scan_chains() or not addrs:
            continue
        uniq = []
        seen = set()
        for addr in addrs:
            if addr not in seen:
                seen.add(addr)
                uniq.append(addr)
        for i in range(0, len(uniq), 30):
            if over_budget():
                log("heartbeat: time budget, skipping remaining DexScreener batches")
                return {ca: v[1] for ca, v in best.items()}
            chunk = uniq[i:i + 30]
            d, e = get_json("https://api.dexscreener.com/tokens/v1/" + chain + "/" + ",".join(chunk))
            if not isinstance(d, list):
                log("dexscreener batch failed:", e)
                continue
            chunk_keys = {normalize_ca(item) for item in chunk}
            for p in d:
                ca = normalize_ca((p.get("baseToken") or {}).get("address"))
                if ca not in chunk_keys:
                    continue
                liq = (p.get("liquidity") or {}).get("usd") or 0
                good_q = _quote_ok(chain, (p.get("quoteToken") or {}).get("address"))
                key = (good_q, liq)   # prefer native/stable quotes, then deepest liquidity
                prev = best.get(ca)
                if prev is None or key > prev[0]:
                    best[ca] = (key, p)
            time.sleep(0.3)
    return {ca: v[1] for ca, v in best.items()}


def num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def present_num(x):
    """Numeric value, or None when the source field is missing."""
    if x is None or isinstance(x, bool):
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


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
    h6, h24 = num(pc.get("h6")), num(pc.get("h24"))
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
    chain = str(p.get("chainId") or "solana").lower()
    ca = normalize_ca(ca)
    vol_h1 = (p.get("volume") or {}).get("h1")
    m = dict(ca=ca, name=(p.get("baseToken") or {}).get("name", "?"), sym=(p.get("baseToken") or {}).get("symbol", "?"),
             mc=mc, liq=liq, age_min=age_min, m5=m5, h1=h1, b1=b1, s1=s1, b5=b5, s5=s5,
             vol1h=num(vol_h1), pair=p.get("pairAddress"), dex=p.get("dexId"),
             c1=present_num(pc.get("h1")), c5=present_num(pc.get("m5")), v1=present_num(vol_h1),
             v5=present_num((p.get("volume") or {}).get("m5")),
             v15=present_num((p.get("volume") or {}).get("m15")),
             h24=present_num(pc.get("h24")), m15=present_num(pc.get("m15")),
             url=p.get("url") or f"https://dexscreener.com/{chain}/{p.get('pairAddress')}",
             quote=(p.get("quoteToken") or {}).get("address"), price=price, image=image,
             socials=socials, chain=chain, pair_created_at=created,
             social_links=narratives.social_urls(p), chain_label=chain_label(chain))
    mc_min = _lim(limits, "mc_min", MC_MIN)
    mc_max = _lim(limits, "mc_max", MC_MAX)
    liq_min = _lim(limits, "liq_min", LIQ_MIN)
    liq_pct = _lim(limits, "liq_pct", LIQ_MIN_PCT_OF_MC)
    age_min_gate = _lim(limits, "age_min", AGE_MIN_MINUTES)
    age_max = _lim(limits, "age_max", AGE_MAX_MINUTES)
    vol_min = _lim(limits, "vol_min", 0)
    vol_liq = _lim(limits, "vol_liq_ratio", VOL_LIQ_MIN_RATIO)
    min_sells = _lim(limits, "min_sells", MIN_SELLS_H1)
    h1_min = _lim(limits, "h1_min", H1_CHANGE_MIN)
    buy_sell = _lim(limits, "buy_sell", BUY_SELL_RATIO_MIN)
    m5_spike = _lim(limits, "m5_spike", M5_SPIKE_MAX)
    drop_max = _lim(limits, "drop_max", DROP_FROM_HIGH_MAX)
    quotes = None if not limits else limits.get("quotes")
    if quotes is None:
        quotes = quotes_for_chain(chain)
    quote = m["quote"] or ""
    if quote not in quotes and quote.lower() not in {q.lower() for q in quotes}:
        return False, "odd quote token", m
    paid = bool(limits and limits.get("paid"))
    if paid:
        m["paid_twitter"] = True
    runner_soft = False
    try:
        import runner
        runner_soft, _runner_why = runner.check(m, pair=p, require_holders=False)
    except Exception:
        runner_soft = False
    if runner_soft:
        m["runner"] = True
    # A real runner may skip cosmetic MC and max-age windows. Safety stays.
    relax_runner = bool(runner_soft)
    if not paid and not relax_runner and not (mc_min <= mc <= mc_max):
        return False, f"MC ${mc:,.0f} out of range", m
    if not paid and relax_runner and mc < mc_min:
        return False, f"MC ${mc:,.0f} out of range", m
    if paid:
        if liq < PAID_LIQ_MIN:
            return False, f"liq ${liq:,.0f} < ${PAID_LIQ_MIN:,} paid-tweet floor", m
    else:
        if chain in EVM_CHAINS and liq < EVM_LIQ_MIN:
            return False, f"liq ${liq:,.0f} < ${EVM_LIQ_MIN:,} EVM floor", m
        if liq < liq_min:
            return False, f"liq ${liq:,.0f} < ${liq_min:,}", m
        if mc <= 0 or liq < liq_pct * mc:
            return False, f"liq only {liq / mc:.0%} of MC" if mc else "liq only 0% of MC", m
        if age_min is None or age_min < age_min_gate:
            return False, f"too new ({age_min and round(age_min)} min)", m
        if age_max and age_min > age_max and not relax_runner:
            return False, f"too old ({round(age_min)} min)", m
        if vol_min and m["vol1h"] < vol_min:
            return False, f"1h volume ${m['vol1h']:,.0f} < ${vol_min:,.0f}", m
        if vol_liq and m["vol1h"] < vol_liq * liq:
            return False, f"1h vol ${m['vol1h']:,.0f} < {vol_liq:.1f}x liquidity", m
        if h1 <= h1_min:
            return False, f"1h change {h1:+.0f}%", m
        if s1 < min_sells:
            return False, f"1h sells {s1:.0f} < {min_sells:.0f}", m
        if b1 / s1 < buy_sell:
            return False, f"1h buys/sells {b1 / s1:.2f} < {buy_sell}", m
        if limits and limits.get("m5_buys_lead") and b5 < s5:
            return False, f"5m buys {b5:.0f} < sells {s5:.0f}", m
        if m5 < 0 and s5 > b5:
            return False, f"red on 5m ({m5:+.0f}%) with sells leading", m
        if m5 <= -drop_max:
            return False, f"dropped {m5:.0f}% in 5m", m
        if m5 >= m5_spike:
            return False, f"5m spike {m5:+.0f}%", m
    for key, val in (("h1_max", h1), ("h6_max", h6), ("h24_max", h24)):
        cap = _lim(limits, key, None)
        if cap is not None and val > cap:
            return False, f"already ran ({key[:-4]} {val:+.0f}% > {cap:.0f}%)", m
    return True, "ok", m


def gecko_momentum(survivors):
    """Adds m15/m30 price changes from GeckoTerminal (one batch call) to approximate drop-from-high."""
    grouped = {}
    for m in survivors:
        if m.get("pair"):
            grouped.setdefault(gecko_network(m.get("chain")), []).append(m["pair"])
    res = {}
    for network, pools in grouped.items():
        for i in range(0, len(pools), 30):
            chunk = pools[i:i + 30]
            d, e = get_json(f"https://api.geckoterminal.com/api/v2/networks/{network}/pools/multi/" + ",".join(chunk),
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
    network = gecko_network(m.get("chain"))
    d, e = get_json(f"https://api.geckoterminal.com/api/v2/networks/{network}/pools/{m['pair']}/trades",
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
def _same_balance_applies(age_min):
    """Missing age is treated as young, so the same-balance check still runs."""
    if age_min is None or isinstance(age_min, bool) or not isinstance(age_min, (int, float)):
        return True
    return age_min < SAME_BALANCE_MAX_AGE_MIN


def bundle_wallet_owners(holder_rows, age_min=None):
    """Owners in the same bundle windows the hard block uses. Empty if none."""
    rows = [(owner, pct) for owner, pct in (holder_rows or []) if pct and pct > 0]
    if not rows:
        return []
    rows.sort(key=lambda item: item[1], reverse=True)
    topn = rows[:BUNDLE_TOP_N]
    owners = []
    asc = sorted(topn, key=lambda item: item[1])
    if _same_balance_applies(age_min) and len(asc) >= SAME_BALANCE_COUNT:
        # Take the densest same-balance window.
        best = []
        for i, (_owner, pct) in enumerate(asc):
            window = [item for item in asc[i:] if item[1] <= pct * (1 + SAME_BALANCE_TOL) / (1 - SAME_BALANCE_TOL)]
            if len(window) > len(best):
                best = window
        if len(best) >= SAME_BALANCE_COUNT:
            owners.extend(owner for owner, _pct in best)
    small = [item for item in asc if item[1] < DIST_BUNDLE_EACH_UNDER]
    if len(small) >= DIST_BUNDLE_COUNT:
        owners.extend(owner for owner, _pct in small)
    # Unique, preserve order.
    out, seen = [], set()
    for owner in owners:
        if owner not in seen:
            seen.add(owner)
            out.append(owner)
    return out


def bundle_sold_exception(ca, holder_rows, pcts, age_min, info, risks):
    """Allow a bundled coin only when the bundle has sold down under the live cap.

    Returns (allowed, why). Unmeasured live holdings stay blocked.
    """
    try:
        import source_scorecard
        state = _LIVE_STATE if isinstance(_LIVE_STATE, dict) else {}
        if source_scorecard.is_distrusted(state, "bundle_sold"):
            return False, "bundle_sold exception auto-disabled"
    except Exception:
        pass
    for rk in risks or []:
        name = str((rk or {}).get("name") or "").lower()
        if "rug" in name or "creator history" in name:
            return False, "creator rug history"
    owners = bundle_wallet_owners(holder_rows, age_min)
    if not owners:
        return False, "bundle wallets unknown"
    live = holders.live_combined_pct(ca, owners)
    if live is None:
        return False, "bundle holding unmeasured"
    if live >= BUNDLE_SOLD_MAX_PCT:
        return False, f"bundle still holds {live:.1f}%"
    info["bundle_sold_pct"] = live
    info["bundle_sold"] = True
    return True, f"bundle sold down to {live:.1f}%"


def bundle_findings(pcts, age_min=None):
    """Bundle strings from the same holder check the filter uses. None if there is nothing to check.

    Same-balance only applies under 7 days. The distributed-bundle check applies at any age.
    """
    if not pcts:
        return None
    found = []
    topn = sorted(pcts, reverse=True)[:BUNDLE_TOP_N]
    asc = sorted(p for p in topn if p > 0)
    if _same_balance_applies(age_min) and len(asc) >= SAME_BALANCE_COUNT:
        n = window_max_count(asc, max_ratio=(1 + SAME_BALANCE_TOL) / (1 - SAME_BALANCE_TOL))
        if n >= SAME_BALANCE_COUNT:
            found.append(f"same-balance bundle ({n} of top {len(topn)} within +-5%)")
    small = [p for p in asc if p < DIST_BUNDLE_EACH_UNDER]
    if len(small) >= DIST_BUNDLE_COUNT:
        n = window_max_count(small, max_ratio=DIST_BUNDLE_MAX_RATIO)
        if n >= DIST_BUNDLE_COUNT:
            found.append(f"distributed bundle ({n} of top {len(topn)} in a narrow band under 1%)")
    return found


def bundle_text(pcts, risks, age_min=None):
    """What to print. None means we do not have evidence either way."""
    named = []
    for rk in risks or []:
        if not isinstance(rk, dict):
            continue
        name = str(rk.get("name") or "")
        if "bundle" in name.lower():
            named.append(name)
    findings = bundle_findings(pcts, age_min)
    if findings is None:
        return "; ".join(named) if named else None
    if findings:
        return "; ".join(named + findings)
    checked = min(len(pcts), BUNDLE_TOP_N)
    tail = f"top {checked} holders checked, no same-balance or distributed bundle"
    if named:
        return "; ".join(named) + "; " + tail
    return tail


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


PUMP_MARKET_TYPES = {"pump_fun_amm", "pumpswap", "pump_fun", "pumpfun"}
DLMM_MARKET_TYPES = {"meteoradlmm", "meteora_dlmm"}
INSIDER_NETWORK_MAX_WALLETS = 100


def _market_type(mk):
    return str((mk or {}).get("marketType") or "").lower()


def _market_lp_usd(mk):
    lp = (mk or {}).get("lp") or {}
    return num(lp.get("quoteUSD")) + num(lp.get("baseUSD"))


def dlmm_side_pool(markets):
    """True when a Meteora DLMM lock figure should not veto the coin.

    Skip those markets when a pump pool (or any other non-DLMM market) holds at
    least half of total LP USD. Also when a pump pool holds at least half of the
    non-DLMM liquidity and at least 30% of total LP. That second case is TWO:
    the pump pool is about 36% of TVL and almost all of the non-DLMM liquidity,
    while Meteora DLMM reports 0% locked. The main non-DLMM pool is still checked.
    """
    parsed = [(_market_type(mk), _market_lp_usd(mk)) for mk in markets or [] if isinstance(mk, dict)]
    total = sum(usd for _mt, usd in parsed)
    if total <= 0:
        return False
    for mt, usd in parsed:
        if mt in DLMM_MARKET_TYPES:
            continue
        if usd >= 0.5 * total:
            return True
    nondlmm = [(mt, usd) for mt, usd in parsed if mt not in DLMM_MARKET_TYPES]
    base = sum(usd for _mt, usd in nondlmm)
    if base <= 0:
        return False
    for mt, usd in nondlmm:
        if mt in PUMP_MARKET_TYPES and usd >= 0.5 * base and usd >= 0.3 * total:
            return True
    return False


def insider_network_pcts_all(nets, supply):
    """Insider percents for every network. Used only by the Big Runner lane."""
    if nets is None:
        return [], False
    rows = [n for n in nets if isinstance(n, dict)]
    if rows and not supply:
        return [], False
    pcts = []
    for net in rows:
        pcts.append((num(net.get("currentHolding")) / supply * 100) if supply else 0.0)
    return pcts, True


def insider_network_pcts(nets, supply):
    """Percents for insider networks of at most 100 wallets. Larger networks are ignored.

    A missing size is kept. Returns (pcts, known). known is False when the list
    is non-empty but supply is missing.
    """
    if nets is None:
        return [], False
    rows = [n for n in nets if isinstance(n, dict)]
    if rows and not supply:
        return [], False
    pcts = []
    for net in rows:
        size = net.get("size")
        if isinstance(size, (int, float)) and not isinstance(size, bool) and size > INSIDER_NETWORK_MAX_WALLETS:
            continue
        pcts.append((num(net.get("currentHolding")) / supply * 100) if supply else 0.0)
    return pcts, True


def rug_analyze(ca, limits=None, age_min=None):
    """Returns (verdict, reason, info). verdict in pass | hard | soft | error.

    limits=None uses the X-scan rug ceilings. The DexScreener pass passes its own copy.
    age_min is the pair age in minutes. Missing age is treated as young for the
    same-balance bundle check.
    """
    creator_max = _lim(limits, "creator_max", CREATOR_MAX_PCT)
    insider_total_max = _lim(limits, "insider_total", INSIDER_TOTAL_MAX_PCT)
    insider_one_max = _lim(limits, "insider_one", INSIDER_ONE_MAX_PCT)
    top_wallet_max = _lim(limits, "top_wallet", TOP_WALLET_MAX_PCT)
    top10_max = _lim(limits, "top10", TOP10_MAX_PCT)
    lp_min = _lim(limits, "lp_min", LP_MIN_LOCKED_PCT)
    holders_min = _lim(limits, "holders_min", 0)
    r, e = get_json(f"https://api.rugcheck.xyz/v1/tokens/{ca}/report", timeout=HTTP_TIMEOUT, tries=3)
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

    skip = holders.exclusion_set(ca, pools)
    holder_rows = [h for h in (r.get("topHolders") or [])
                   if isinstance(h, dict) and h.get("address") not in skip and h.get("owner") not in skip]
    pcts = holders.wallet_pcts(r.get("topHolders"), skip)
    if not pcts:
        fetched = holders.rpc_pcts(ca, exclude=pools)
        if fetched:
            pcts = fetched
            info_source = "solana-rpc"
        else:
            info_source = ""
    else:
        info_source = "rugcheck"
    top_wallet = max(pcts) if pcts else 0.0
    top10 = sum(sorted(pcts, reverse=True)[:10])
    creator = r.get("creator")
    creator_pct = 0.0
    for h in holder_rows:
        if creator and creator in (h.get("address"), h.get("owner")):
            creator_pct = max(creator_pct, num(h.get("pct")))
    if supply and r.get("creatorBalance"):
        creator_pct = max(creator_pct, num(r["creatorBalance"]) / supply * 100)
    insider_known = "insiderNetworks" in r
    if insider_known:
        nets = r.get("insiderNetworks") or []
        if limits and limits.get("insider_include_large"):
            # Big Runner judges insider wallets as a % of supply, including large graphs.
            net_pcts, pct_known = insider_network_pcts_all(nets, supply)
        else:
            net_pcts, pct_known = insider_network_pcts(nets, supply)
        if not pct_known:
            insider_known = False
            net_pcts = []
    else:
        net_pcts = []
    ins_total, ins_one = sum(net_pcts), (max(net_pcts) if net_pcts else 0.0)
    info.update(
        holders=r.get("totalHolders"),
        creator_pct=creator_pct,
        creator_known=bool(r.get("creator")) or r.get("creatorBalance") is not None,
        insiders=ins_total if insider_known else None,
        insiders_known=insider_known,
        holders_source=info_source,
        top_wallet=top_wallet if pcts else None,
        top_wallet_known=bool(pcts),
        top10=top10 if pcts else None,
        top10_known=bool(pcts),
        mint_off=(r.get("mintAuthority") is None) if "mintAuthority" in r else None,
        mint_known="mintAuthority" in r,
        freeze_off=(r.get("freezeAuthority") is None) if "freezeAuthority" in r else None,
        freeze_known="freezeAuthority" in r,
        score=r.get("score_normalised") if isinstance(r.get("score_normalised"), (int, float)) else None,
        score_known=isinstance(r.get("score_normalised"), (int, float)),
        bundle=bundle_text(pcts, r.get("risks"), age_min),
    )

    # LP lock: PumpSwap / bonding-curve AMMs are not held to the 90% lock.
    # A Meteora DLMM that reports no lock (missing or 0) is skipped when the
    # main pool is large enough. That main pool still has to pass below.
    # The alert text uses the measured percent, not a blanket "burned".
    lp_bits = []
    skip_dlmm = dlmm_side_pool(markets)
    for mk in markets:
        mt = _market_type(mk)
        lp = mk.get("lp") or {}
        usd = _market_lp_usd(mk)
        if skip_dlmm and mt in DLMM_MARKET_TYPES and (lp.get("lpLockedPct") is None or num(lp.get("lpLockedPct")) == 0):
            lp_bits.append(f"{mt}; DLMM lock skipped (main pool checked)")
            continue
        if mt in PUMP_MARKET_TYPES:
            if lp.get("lpLockedPct") is not None:
                lp_bits.append(f"{num(lp.get('lpLockedPct')):.0f}% locked/burned ({mt})")
            else:
                lp_bits.append(f"{mt}; lock % not reported")
            continue
        if usd < 2000:
            continue
        if lp.get("lpLockedPct") is None:
            lp_bits.append(f"{mt}; lock % not reported")
            info["lp"] = "; ".join(lp_bits)
            return "hard", f"LP not locked (0% on {mt})", info
        locked = num(lp.get("lpLockedPct"))
        lp_note = f"{locked:.0f}% locked/burned ({mt})"
        lp_bits.append(lp_note)
        if locked < lp_min:
            info["lp"] = "; ".join(lp_bits)
            return "hard", f"LP not locked ({locked:.0f}% on {mt})", info
    info["lp"] = "; ".join(lp_bits) if lp_bits else None

    if r.get("rugged"):
        return "hard", "RugCheck says rugged", info
    if r.get("mintAuthority") is not None:
        return "hard", "mint authority set", info
    if r.get("freezeAuthority") is not None:
        return "hard", "freeze authority set", info
    for rk in r.get("risks") or []:
        name = (rk.get("name") or "")
        if "copycat" in name.lower():
            return "hard", f"copycat risk ({name})", info
        if (rk.get("level") or "").lower() == "danger":
            return "hard", f"danger risk: {name}", info
    caps = holders.limits()
    caps["dev_max_pct"] = min(float(creator_max), caps["dev_max_pct"])
    caps["single_max_pct"] = min(float(top_wallet_max), caps["single_max_pct"])
    caps["top10_max_pct"] = min(float(top10_max), caps["top10_max_pct"])
    caps["insider_max_pct"] = min(float(insider_total_max), caps["insider_max_pct"])
    ok_holders, holder_why = holders.judge(
        pcts, creator_pct, info.get("creator_known"), ins_total, insider_known, caps,
    )
    if not ok_holders:
        return "hard", holder_why, info
    if ins_one > insider_one_max:
        return "hard", f"one insider network holds {ins_one:.1f}%", info
    if holders_min and (info.get("holders") or 0) < holders_min:
        return "hard", f"holders {info.get('holders') or 0} < {holders_min}", info

    findings = bundle_findings(pcts, age_min) or []
    rug_bundle = any("bundle" in str((rk or {}).get("name") or "").lower() for rk in (r.get("risks") or []))
    if findings or rug_bundle:
        rows = holders.wallet_rows(r.get("topHolders"), skip)
        allowed, why = bundle_sold_exception(ca, rows, pcts, age_min, info, r.get("risks"))
        if not allowed:
            return "hard", (findings[0] if findings else "bundle risk") + f" ({why})", info
        info["bundle"] = (info.get("bundle") or "bundle") + f"; sold down, {why}"
    return "pass", "ok", info


def safety_analyze(m, limits=None):
    """Solana stays on RugCheck. BSC and Base use GoPlus. Ink uses GeckoTerminal. All fail closed."""
    m = m or {}
    chain = str(m.get("chain") or "solana").lower()
    ca = normalize_ca(m.get("ca"))
    if chain == "ink":
        return ink_safety.analyze(
            ca, get_json, liq=m.get("liq"), sells=m.get("s1"), timeout=HTTP_TIMEOUT,
        )
    if chain in GOPLUS_CHAINS:
        return evm_safety.analyze(ca, chain, get_json, liq=m.get("liq"), timeout=HTTP_TIMEOUT)
    if chain != "solana":
        return "hard", f"no safety checker for {chain}", {}
    verdict, why, info = rug_analyze(ca, limits, age_min=m.get("age_min"))
    if verdict == "pass" and isinstance(info, dict) and info.get("bundle_sold"):
        m["lane"] = "bundle_sold"
        m["bundle_sold"] = True
    return verdict, why, info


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
    paid_s = 0.08 if m.get("dex_paid") else 0.0
    return 0.3 * age_s + 0.2 * mc_s + 0.25 * ratio_s + 0.25 * growth_s + paid_s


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
    if m.get("dex_paid"):
        c += 4
    prior = m.get("deployer_prior")
    if isinstance(prior, int) and not isinstance(prior, bool) and prior < DEPLOYER_BONUS_UNDER:
        c += 3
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


def _card(m, info, lane_tag="", entry_reason="", hold_line=None):
    """The one radar card. Confidence is omitted when the inputs were not measured."""
    conf = None
    if isinstance(info.get("top10"), (int, float)) and isinstance(info.get("insiders"), (int, float)):
        try:
            conf = confidence(m, info)
        except Exception:
            conf = None
    return alertcard.build_card(
        m, info, confidence=conf, hold_line=hold_line, lane_tag=lane_tag, entry_reason=entry_reason,
    )


def build_alert(m, info):
    """VIP card used by the main scanner. Same function the other lanes call."""
    text, _preview = _card(
        m, info,
        lane_tag=m.get("lane_tag") or "",
        entry_reason=m.get("entry_reason") or "",
    )
    return text


def _explicitly_known(info, key):
    """False only when the report said this field was not present. Missing flag means use the value."""
    aliases = {
        "creator_pct": "creator_known",
        "mint_off": "mint_known",
        "freeze_off": "freeze_known",
    }
    for name in (key + "_known", aliases.get(key)):
        if name and name in info:
            return bool(info[name])
    return None


def _known_pct(info, key, label):
    if _explicitly_known(info, key) is False:
        return f"{label}: unknown"
    val = info.get(key)
    if not isinstance(val, (int, float)):
        return f"{label}: unknown"
    return f"{label}: {val:.1f}%"


def _known_flag(info, key, label, on_text, off_text):
    if _explicitly_known(info, key) is False:
        return f"{label}: unknown"
    val = info.get(key)
    if not isinstance(val, bool):
        return f"{label}: unknown"
    return f"{label}: {off_text if val else on_text}"


def safety_lines(info):
    """Each line is a measured value, or unknown. Nothing here is a fixed 'safe' claim."""
    info = info or {}
    mint = _known_flag(info, "mint_off", "Mint", "ON", "off")
    freeze = _known_flag(info, "freeze_off", "Freeze", "ON", "off")
    if mint.endswith("unknown") or freeze.endswith("unknown"):
        auth = "Mint/freeze: unknown"
    else:
        mint_v = mint.split(": ", 1)[1]
        freeze_v = freeze.split(": ", 1)[1]
        auth = "Mint/freeze: off" if mint_v == "off" and freeze_v == "off" else "Mint/freeze: ON"
    lp = info.get("lp")
    lp_line = f"LP: {html_escape(lp)}" if isinstance(lp, str) and lp.strip() else "LP: unknown"
    if "score_known" in info and not info["score_known"]:
        rug = "RugCheck: unknown"
    elif isinstance(info.get("score"), (int, float)):
        rug = f"RugCheck: {info['score']:g}"
    else:
        rug = "RugCheck: unknown"
    bundle = info.get("bundle")
    bundle_line = f"Bundle: {html_escape(bundle)}" if isinstance(bundle, str) and bundle.strip() else "Bundle: unknown"
    return [
        _known_pct(info, "creator_pct", "Dev"),
        _known_pct(info, "insiders", "Insiders"),
        bundle_line,
        _known_pct(info, "top_wallet", "Biggest wallet"),
        _known_pct(info, "top10", "Top 10"),
        auth,
        lp_line,
        rug,
    ]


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


_LOGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "logos")
_TRADE_LOGOS = (
    ("fomo.png", "Fomo"),
    ("phantom.png", "Phantom"),
    ("axiom.png", "Axiom"),
)


MIN_ALERT_IMAGE_WIDTH = 800


def _trade_label_font(slot):
    """Font small enough that Fomo, Phantom, and Axiom each stay inside one third of the strip."""
    from PIL import ImageFont
    path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    labels = [label for _fn, label in _TRADE_LOGOS]
    limit = max(24, slot - 20)
    size = min(32, max(14, int(slot / 9)))
    while size > 10:
        try:
            font = ImageFont.truetype(path, size)
        except OSError:
            return ImageFont.load_default()
        if all(font.getlength(label) <= limit for label in labels):
            return font
        size -= 1
    try:
        return ImageFont.truetype(path, 10)
    except OSError:
        return ImageFont.load_default()


def labels_fit(width):
    slot = width / 3
    font = _trade_label_font(slot)
    limit = max(24, slot - 20)
    return all(font.getlength(label) <= limit for _fn, label in _TRADE_LOGOS)


def stamp_trade_logos(img):
    """Add a Fomo / Phantom / Axiom strip. Narrow pictures are scaled up to 800px first."""
    from PIL import Image, ImageDraw
    img = img.convert("RGBA")
    w, h = img.size
    if w < MIN_ALERT_IMAGE_WIDTH:
        h = max(1, int(h * MIN_ALERT_IMAGE_WIDTH / max(w, 1)))
        w = MIN_ALERT_IMAGE_WIDTH
        img = img.resize((w, h), Image.Resampling.LANCZOS)
    elif w > 1080:
        h = max(1, int(h * 1080 / w))
        w = 1080
        img = img.resize((w, h), Image.Resampling.LANCZOS)
    footer = 168
    canvas = Image.new("RGBA", (w, h + footer), (8, 9, 14, 255))
    canvas.paste(img, (0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, h, w, h + 4), fill=(232, 197, 71, 255))
    slot = w / 3
    font = _trade_label_font(slot)
    icon = min(84, int(slot * 0.45))
    for i, (filename, label) in enumerate(_TRADE_LOGOS):
        cx = int(slot * i + slot / 2)
        path = os.path.join(_LOGO_DIR, filename)
        top = h + 16
        if os.path.exists(path):
            try:
                logo = Image.open(path).convert("RGBA")
                logo.thumbnail((icon, icon), Image.Resampling.LANCZOS)
                canvas.paste(logo, (cx - logo.size[0] // 2, top), logo)
            except OSError:
                draw.rounded_rectangle((cx - icon // 2, top, cx + icon // 2, top + icon), radius=12, fill=(40, 36, 64, 255))
        else:
            draw.rounded_rectangle((cx - icon // 2, top, cx + icon // 2, top + icon), radius=12, fill=(40, 36, 64, 255))
        draw.text((cx, h + footer - 30), label, font=font, fill=(245, 240, 230, 255), anchor="mt")
    return canvas.convert("RGB")


def compose_alert_image(m, out_path):
    """Coin picture when DexScreener has one, otherwise the banner, plus the three app logos."""
    from io import BytesIO
    from PIL import Image
    base = None
    url = m.get("image") if isinstance(m.get("image"), str) and str(m.get("image")).startswith("https://") else ""
    if url:
        try:
            r = SESSION.get(url, timeout=12)
            if r.status_code == 200 and r.content:
                base = Image.open(BytesIO(r.content))
        except (OSError, requests.RequestException):
            base = None
    if base is None:
        render_banner(m, out_path)
        base = Image.open(out_path)
    stamp_trade_logos(base).save(out_path, "PNG")
    return out_path


def redact(s, token):
    return s.replace(token, "***") if token else s


def telegram_payload(text, chat_id, reply_markup=None, photo_url=None, preview_url=None):
    """sendPhoto when a real logo URL is short enough for a caption, otherwise sendMessage."""
    photo = photo_url if isinstance(photo_url, str) and photo_url.startswith("https://") and len(text) <= 1024 else ""
    preview = preview_url if isinstance(preview_url, str) and preview_url.startswith("https://") else ""
    if photo:
        payload = {"chat_id": chat_id, "photo": photo, "caption": text, "parse_mode": "HTML"}
        method = "sendPhoto"
    else:
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if preview:
            payload["link_preview_options"] = {"is_disabled": False, "url": preview}
        else:
            payload["link_preview_options"] = {"is_disabled": True}
        method = "sendMessage"
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return method, payload


def telegram_retry_after(response, default=3, cap=HTTP_TIMEOUT):
    """Seconds to wait after Telegram 429. Capped so one limit cannot stall the scan."""
    try:
        raw = (response.json().get("parameters") or {}).get("retry_after", default)
        return min(max(int(raw), 1), cap)
    except (TypeError, ValueError, AttributeError):
        return default


def _tg_send(token, method, payload):
    url = f"https://api.telegram.org/bot{token}/{method}"
    err = "no response"
    for attempt in range(3):
        try:
            r = SESSION.post(url, json=payload, timeout=HTTP_TIMEOUT)
            if r.status_code == 429:
                err = "HTTP 429"
                if attempt == 2 or over_budget():
                    break
                time.sleep(telegram_retry_after(r))
                continue
            if r.status_code == 200 and r.json().get("ok"):
                return True, "sent"
            note = redact(r.text[:150], token)
            if r.status_code in (400, 403):
                note = "bot is not an admin of that chat, or it cannot post there. " + note
            return False, f"Telegram HTTP {r.status_code}: {note}"
        except requests.RequestException:
            err = "RequestException"  # the exception text contains the request URL
            if attempt == 2 or over_budget():
                break
            time.sleep(1.0 * (attempt + 1))
    return False, f"Telegram error: {err}"


def _tg_send_photo_file(token, chat_id, text, reply_markup, path):
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    data = {"chat_id": str(chat_id), "caption": text, "parse_mode": "HTML"}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)
    err = "no response"
    for attempt in range(3):
        try:
            with open(path, "rb") as f:
                r = SESSION.post(
                    url,
                    data=data,
                    files={"photo": ("alert.png", f, "image/png")},
                    timeout=HTTP_TIMEOUT,
                )
            if r.status_code == 429:
                err = "HTTP 429"
                if attempt == 2 or over_budget():
                    break
                time.sleep(telegram_retry_after(r))
                continue
            if r.status_code == 200 and r.json().get("ok"):
                return True, "sent"
            note = redact(r.text[:150], token)
            if r.status_code in (400, 403):
                note = "bot is not an admin of that chat, or it cannot post there. " + note
            return False, f"Telegram HTTP {r.status_code}: {note}"
        except requests.RequestException:
            err = "RequestException"
            if attempt == 2 or over_budget():
                break
            time.sleep(1.0 * (attempt + 1))
        except OSError:
            return False, "banner file missing"
    return False, f"Telegram error: {err}"


def _send_markup(send, reply_markup):
    """Send, then drop button color on HTTP 400, then drop custom-emoji icons if those are rejected."""
    ok, msg = send(reply_markup)
    if not ok and reply_markup and "HTTP 400" in (msg or "") and links.markup_has_style(reply_markup):
        log("button color rejected, sending without style:", msg)
        reply_markup = links.without_button_styles(reply_markup)
        ok, msg = send(reply_markup)
    if ok or not links.markup_has_icons(reply_markup):
        return ok, msg
    log("button icons were rejected, sending without them:", msg)
    return send(links.without_button_icons(reply_markup))


def post_telegram(text, token, chat_id, reply_markup=None, photo_url=None, photo_path=None, preview_url=None):
    """DexScreener image via sendPhoto. Text, with the tweet preview, when there is no image."""
    caption_ok = len(text) <= 1024
    if caption_ok and isinstance(photo_url, str) and photo_url.startswith("https://"):
        ok, msg = _send_markup(
            lambda markup: _tg_send(token, *telegram_payload(text, chat_id, markup, photo_url, preview_url)),
            reply_markup,
        )
        if ok:
            return True, msg
        log("logo post failed, sending text:", msg)
    if caption_ok and photo_path and os.path.exists(photo_path):
        ok, msg = _send_markup(
            lambda markup: _tg_send_photo_file(token, chat_id, text, markup, photo_path),
            reply_markup,
        )
        if ok:
            return True, msg
        log("image post failed, sending text:", msg)
    return _send_markup(
        lambda markup: _tg_send(token, *telegram_payload(text, chat_id, markup, None, preview_url)),
        reply_markup,
    )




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
        vol_liq_ratio=VOL_LIQ_MIN_RATIO, min_sells=MIN_SELLS_H1,
        h1_min=DEX_H1_CHANGE_MIN, buy_sell=DEX_BUY_SELL_RATIO_MIN, m5_spike=DEX_M5_SPIKE_MAX,
        drop_max=DEX_DROP_FROM_HIGH_MAX, creator_max=DEX_CREATOR_MAX_PCT,
        insider_total=DEX_INSIDER_TOTAL_MAX_PCT, insider_one=DEX_INSIDER_ONE_MAX_PCT,
        top_wallet=DEX_TOP_WALLET_MAX_PCT, top10=DEX_TOP10_MAX_PCT, lp_min=DEX_LP_MIN_LOCKED_PCT,
        holders_min=DEX_HOLDERS_MIN,
    )


def valid_for_chain(ca, chain):
    chain = str(chain or "").lower()
    if chain == "solana":
        return valid_ca(ca)
    if chain in ("robinhood", "bsc", "base", "ink"):
        return valid_evm_ca(ca)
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
    "frog", "moon", "doge",
)


def collect_dex_candidates(state, cap):
    """Up to `cap` Solana mints. Search is paced under DexScreener's limit. No single-letter queries."""
    found = {}  # key -> (chain, ca, pair or None)
    cap = max(1, min(int(cap), 1000))

    def add(chain, ca, pair=None):
        chain = str(chain or "").lower()
        ca = normalize_ca(ca)
        if len(found) >= cap or chain not in scan_chains() or not valid_for_chain(ca, chain):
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
                addr = normalize_ca(row.get("tokenAddress"))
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


def gate_alert(state, m, info=None, pair=None):
    """Reason + duplicate gate. Existing lane thresholds stay unchanged.

    Fresh, tweet, and DexScreener posts all run through narratives.verifiable_reason,
    which keeps tweet/catalyst coins up to the existing MC caps and requires
    untweeted coins to match the early-runner breakout profile at or under
    NON_CATALYST_MAX_MC (default $100K).
    """
    narratives.note_peak_mc(state, m.get("ca"), m.get("mc") or m.get("peak_mc"))
    narratives.attach_narrative_fields(m, state, pair)
    meta = FRESH_META.get(m.get("ca")) or {}
    if meta.get("sources") and not m.get("sources"):
        m["sources"] = list(meta.get("sources") or [])
    if "dex_takeovers" in (m.get("sources") or []):
        m["takeover"] = True
    ok, why, _matched = narratives.verifiable_reason(m, state, pair=pair, info=info)
    if not ok:
        log(f"skip {m.get('sym')}: {why}")
        decisionlog.record(m.get("lane") or m.get("source") or "main", m.get("ca"), m.get("sym"), "skip", why)
        return False
    allow, why2 = narratives.should_alert(state, m.get("ca"), m)
    if not allow:
        log(f"skip {m.get('sym')}: {why2}")
        decisionlog.record(m.get("lane") or m.get("source") or "main", m.get("ca"), m.get("sym"), "skip", why2)
        return False
    return True


_REMOTE_ALERTED = {"ts": 0.0, "cas": set()}


def _remote_alerted_cas():
    """CAs already posted by the other live workflow. Empty on a fetch miss."""
    now = time.time()
    if now - float(_REMOTE_ALERTED.get("ts") or 0) < 20 and _REMOTE_ALERTED.get("cas") is not None:
        return _REMOTE_ALERTED["cas"]
    cas = set()
    try:
        raw, err = get_json(
            "https://raw.githubusercontent.com/vonisthegoat/Meme-coin-scanner/main/state.json",
            tries=1,
            timeout=8,
        )
        if isinstance(raw, dict):
            cas = set((raw.get("alerted") or {}) if isinstance(raw.get("alerted"), dict) else [])
            cas.update((raw.get("call_log") or {}) if isinstance(raw.get("call_log"), dict) else [])
    except Exception:
        cas = set()
    _REMOTE_ALERTED["ts"] = now
    _REMOTE_ALERTED["cas"] = cas
    return cas


def already_posted(state, metrics):
    """One CA posts once, unless Big Runner cooldown or a new catalyst allows it."""
    metrics = metrics if isinstance(metrics, dict) else {}
    ca = metrics.get("ca")
    if not ca:
        return False
    if ca in X_REPUMP:
        return False
    local = ca in (state.get("alerted") or {}) or ca in (state.get("call_log") or {})
    remote = ca in _remote_alerted_cas()
    if not local and not remote:
        return False
    if remote and not local:
        return True
    lane = str(metrics.get("lane") or metrics.get("source") or "")
    if lane == "big_runner" or metrics.get("big_runner"):
        try:
            import big_runner
            blocked, _why = big_runner.cooldown_blocks(state, ca, metrics.get("mc"))
            return bool(blocked)
        except Exception:
            return True
    return True


def deliver_alert(state, token, chat_id, m, info):
    """Post one VIP card. The photo is the DexScreener image when that URL exists."""
    if already_posted(state, m):
        log(f"skip {m.get('sym')}: already called")
        decisionlog.record(m.get("lane") or m.get("source") or "main", m.get("ca"), m.get("sym"), "skip", "already called")
        return False
    try:
        import source_scorecard
        lane = str(m.get("lane") or m.get("source") or "")
        if lane and source_scorecard.is_distrusted(state, lane):
            log(f"skip {m.get('sym')}: source {lane} auto-distrusted")
            return False
    except Exception:
        pass
    try:
        import brag_block
        if brag_block.blocked(state, m.get("ca")):
            log(f"skip {m.get('sym')}: already bragged by a watched group")
            decisionlog.record(m.get("lane") or m.get("source") or "main", m.get("ca"), m.get("sym"), "skip", "bragged_cas")
            return False
    except Exception:
        pass
    if not gate_alert(state, m, info):
        return False
    try:
        import dex_paid
        dex_paid.mark(m, getter=get_json)
    except Exception:
        m["dex_paid"] = bool(m.get("dex_paid"))
    try:
        import postgate
        ok, why, _pair = postgate.confirm(state, m, info)
        if not ok:
            log(f"skip {m.get('sym')}: {why}")
            decisionlog.record(m.get("lane") or m.get("source") or "main", m.get("ca"), m.get("sym"), "skip", why)
            if str(why).startswith("fading"):
                postgate.mark_fading(state, m.get("ca"), why)
            return False
    except Exception as exc:
        log("momentum gate error:", type(exc).__name__)
        return False
    text, preview = _card(m, info, lane_tag=m.get("lane_tag") or "", entry_reason=m.get("entry_reason") or "")
    keyboard = links.vip_keyboard(m["ca"], m.get("url"), m.get("tweet_url"), chain=m.get("chain"))
    photo = m.get("image") if isinstance(m.get("image"), str) and str(m.get("image")).startswith("https://") else ""
    if DRY_RUN:
        print("\n----- DRY RUN: would post to Telegram -----\n" + text)
        print("photo:", photo or "text only")
        print("buttons:", json.dumps(keyboard))
        print("-------------------------------------------\n")
        _remember_call(state, m)
        return True
    ok, msg = post_telegram(text, token, chat_id, keyboard, photo or None, None, preview)
    log(f"post {m.get('sym')}: {msg}")
    if not ok:
        return False
    _remember_call(state, m)
    try:
        followups.maybe_teaser(state, token, DRY_RUN, hint={
            "chain": m.get("chain") or "solana",
            "mc": m.get("mc"),
            "score": info.get("score"),
            "called_ts": time.time(),
        })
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
    prev = (state.get("alerted") or {}).get(m["ca"])
    ids = []
    if isinstance(prev, dict):
        ids = [str(item) for item in (prev.get("catalyst_ids") or [])]
    if m.get("catalyst_id") and str(m["catalyst_id"]) not in ids:
        ids.append(str(m["catalyst_id"]))
    if ids:
        rec["catalyst_ids"] = ids[-20:]
    rec["lane"] = m.get("lane") or ("tweet" if m.get("tweet_url") or m.get("source") == "x" else m.get("source") or "fresh")
    state.setdefault("alerted", {})[m["ca"]] = rec
    state.setdefault("call_log", {})[m["ca"]] = dict(rec)
    try:
        narratives.mark_alerted_track(state, m["ca"], m)
    except Exception as exc:
        log("track alert mark failed", type(exc).__name__)
    try:
        statsbook.record_alert(state, m)
    except Exception as exc:
        log("stats record failed", type(exc).__name__)


def run_dex_fallback(state, token, chat_id):
    """One post at most. Nothing if every coin fails the gates or the rug check."""
    gate = dex_gate()
    items = collect_dex_candidates(state, dex_candidate_cap())
    pairs = _pairs_for_items(items)
    now = time.time()
    survivors = []
    for chain, ca, _pair in items:
        try:
            key = ca.lower() if str(ca).startswith("0x") else ca
            p = pairs.get(key)
            if not p:
                state["checked"][key] = {"ts": now, "kind": "prefail", "why": "no pair"}
                continue
            limits = dict(gate)
            limits["quotes"] = DEX_QUOTES.get(chain) or DEX_QUOTES["solana"]
            ok, why, m = prefilter(ca, p, limits)
            m["source"] = "dexscreener"
            try:
                narratives.note_peak_mc(state, key, m.get("mc"))
            except Exception:
                pass
            if ok:
                survivors.append(m)
            else:
                state["checked"][key] = {"ts": now, "kind": "prefail", "why": why[:80]}
        except Exception as exc:
            log("heartbeat: coin error", str(ca)[:16], type(exc).__name__)
    log(f"DexScreener pre-filter: {len(survivors)} of {len(items)}")
    if not survivors or over_budget():
        return 0
    pcs = gecko_momentum(survivors[:30]) if survivors else {}
    kept = []
    for m in survivors:
        try:
            ok, why = drop_check(m, pcs.get(m.get("pair")), gate["drop_max"])
            if ok:
                kept.append(m)
            else:
                state["checked"][m["ca"]] = {"ts": now, "kind": "prefail", "why": why[:80]}
        except Exception as exc:
            log("heartbeat: coin error", m.get("sym"), type(exc).__name__)
    survivors = kept
    survivors.sort(key=early_runner_score, reverse=True)
    passed = []
    for m in survivors[:MAX_DEEP_CHECKS]:
        if over_budget():
            log("time budget reached, skipping remaining rug checks")
            break
        try:
            verdict, why, info = safety_analyze(m, gate)

            time.sleep(0.5)
            if verdict == "pass":
                passed.append((m, info))
                state["checked"][m["ca"]] = {"ts": now, "kind": "pass", "holders": info.get("holders")}
            else:
                kind = "hard" if verdict == "hard" else "soft"
                state["checked"][m["ca"]] = {"ts": now, "kind": kind, "why": why[:80], "holders": info.get("holders")}
                log(f"BLOCKED {m['sym']}: {why}")
        except Exception as exc:
            log("heartbeat: coin error", m.get("sym"), type(exc).__name__)
    if not passed:
        log("DexScreener fallback: nothing passed")
        return 0
    posted = 0
    for m, info in passed:
        if deliver_alert(state, token, chat_id, m, info):
            log(f"DexScreener posted {m['sym']}")
            posted += 1
    return posted


def persist(state, token, chat_id, checked=None):
    if not DRY_RUN or os.environ.get("STATE_PATH"):
        save_state(state)
    log(f"heartbeat: ok checked={checked if checked is not None else '?'}")



# ------------------------------------------------------------------ main
def main():
    global _LIVE_STATE
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = links.vip_chat_id()
    if not DRY_RUN and not token:
        log("TELEGRAM_BOT_TOKEN is not set (add it as a repo secret). Use DRY_RUN=1 to test without it.")
        return 1
    if not DRY_RUN and not chat_id:
        log("TELEGRAM_CHAT_ID is not set. Add it as a repository variable or secret.")
        return 1
    log(f"heartbeat: phase=start | DRY_RUN={DRY_RUN} | chat={'set' if chat_id else 'unset'}")
    state = load_state()
    _LIVE_STATE = state
    log("heartbeat: phase=brag-block")
    try:
        import brag_block
        brag_block.harvest_watched(state, sys.modules[__name__], log=log)
    except Exception as exc:
        log("brag harvest error:", type(exc).__name__)
    log("heartbeat: phase=trial")
    try:
        trial.run(state, token, DRY_RUN, chat_id)
    except Exception as e:
        log("trial error:", redact(f"{type(e).__name__}: {e}", token))
    log("heartbeat: phase=followups")
    try:
        followups.run(state, token, DRY_RUN, chat_id)
    except Exception as e:
        log("followups error:", redact(f"{type(e).__name__}: {e}", token))
    now = time.time()
    summary = {"candidates": 0, "prefilter_pass": 0, "deep_pass": 0, "posted": 0}
    blocked = []

    log("heartbeat: phase=narratives")
    try:
        extra = narratives.run(state, scanner=sys.modules[__name__])
        log(f"narratives: {len(state.get('narratives') or {})} topics, {len(extra)} matching mints")
    except Exception as e:
        log("narrative error:", redact(f"{type(e).__name__}: {e}", token))
        extra = []
    log("heartbeat: phase=sources")
    cands, rep = pull_candidates(state)
    narratives.set_x_data_unavailable(X_SEARCH_FAILED or not X_SEARCH_ENABLED)
    if X_SEARCH_FAILED or not X_SEARCH_ENABLED:
        log("X data unavailable; tweet and catalyst requirements skipped this run")
    log("sources:", json.dumps(rep))
    summary["candidates"] = len(cands)
    if not cands:
        log("X scan: no contract addresses this run")

    log("heartbeat: phase=pairs")
    pairs = fetch_pairs(cands) if cands else {}
    log(f"dexscreener pairs for {len(pairs)}/{len(cands)} candidates")
    survivors = []
    reasons = {}
    paid_copycats = paid_copycat_map(pairs)
    for ca in cands:
        if over_budget():
            log("heartbeat: time budget, skipping remaining pre-filter")
            break
        try:
            ca = normalize_ca(ca)
            p = pairs.get(ca)
            if not p:
                reasons["no DexScreener pair"] = reasons.get("no DexScreener pair", 0) + 1
                state["checked"][ca] = {"ts": now, "kind": "prefail", "why": "no pair"}
                continue
            if ca in paid_copycats:
                why = f"copycat of {paid_copycats[ca]} from the same tweet"
                reasons["paid-tweet copycat"] = reasons.get("paid-tweet copycat", 0) + 1
                state["checked"][ca] = {"ts": now, "kind": "prefail", "why": why[:80]}
                decisionlog.record("tweet", ca, base.get("symbol") or "", "fail", why)
                continue
            base = (p.get("baseToken") or {})
            limits, cat = tweet_limits_for(ca, base.get("symbol") or "", base.get("name") or "")
            ok, why, m = prefilter(ca, p, limits)
            hit = X_HITS.get(ca)
            meta = X_META.get(ca) or {}
            if hit:
                m["tweet_url"] = hit
                m["tweet_handle"] = meta.get("handle") or ""
                m["tweet_likes"] = meta.get("likes")
                m["tweet_reposts"] = meta.get("reposts")
                m["tweet_views"] = meta.get("views")
                m["tweet_text"] = meta.get("text") or ""
                m["tweet_followers"] = meta.get("followers")
                m["lane"] = "tweet"
            try:
                narratives.track_coin(state, ca, m)
            except Exception:
                pass
            try:
                narratives.note_peak_mc(state, ca, m.get("mc"))
            except Exception:
                pass
            if cat and ca in (state.get("alerted") or {}):
                m["lane_tag"] = cat["header"]
                m["catalyst_id"] = cat["id"]
                m["entry_reason"] = f"{cat['label']} posted again."
                if cat.get("url"):
                    m["tweet_url"] = cat["url"]
                if cat.get("handle"):
                    m["tweet_handle"] = cat["handle"]
                m["lane"] = "tweet"
            elif cat:
                m["catalyst_id"] = cat["id"]
            if ok:
                survivors.append(m)
            else:
                key = re.sub(r"[\d$,.+\-%]+", "#", why)
                reasons[key] = reasons.get(key, 0) + 1
                state["checked"][ca] = {"ts": now, "kind": "prefail", "why": why[:80]}
                decisionlog.record("tweet" if ca in X_HITS else "main", ca, "", "fail", why)
        except Exception as exc:
            log("heartbeat: coin error", str(ca)[:16], type(exc).__name__)
    log("pre-filter blocks:", json.dumps(reasons))

    if survivors:
        enrich_unique_buyers(survivors)
        kept = []
        for m in survivors:
            try:
                why = unique_buyer_reason(m["ca"])
                if why:
                    key = re.sub(r"[\d$,.+\-%]+", "#", why)
                    reasons[key] = reasons.get(key, 0) + 1
                    state["checked"][m["ca"]] = {"ts": now, "kind": "prefail", "why": why[:80]}
                    blocked.append((m, why))
                    continue
                meta = FRESH_META.get(m["ca"]) or {}
                prior = meta.get("deployer_prior")
                if isinstance(prior, int) and not isinstance(prior, bool):
                    m["deployer_prior"] = prior
                m["source"] = "x" if m["ca"] in X_HITS else "fresh"
                srcs = (FRESH_META.get(m["ca"]) or {}).get("sources") or []
                if m["source"] == "fresh" and "gecko_trending_5m" in srcs:
                    m["source"] = "gecko_trending"
                    m["lane"] = m.get("lane") or "gecko_trending"
                kept.append(m)
            except Exception as exc:
                log("heartbeat: coin error", m.get("sym"), type(exc).__name__)
        survivors = kept
        log("after unique-buyer check:", ", ".join(
            f"{m['sym']}(${m['mc'] / 1000:.0f}K, buyers {(FRESH_META.get(m['ca']) or {}).get('buyers')})"
            for m in survivors) or "none")

    if survivors:
        pcs = gecko_momentum(survivors)
        kept = []
        for m in survivors:
            try:
                if m.get("ca") in PAID_X:
                    # Paid-Twitter coins are not blocked for a pullback; the hasn't-run caps still apply.
                    ok, why = True, "ok"
                else:
                    ok, why = drop_check(m, pcs.get(m["pair"]))
                if ok:
                    kept.append(m)
                else:
                    blocked.append((m, why))
                    state["checked"][m["ca"]] = {"ts": now, "kind": "prefail", "why": why[:80]}
            except Exception as exc:
                log("heartbeat: coin error", m.get("sym"), type(exc).__name__)
        survivors = kept
    summary["prefilter_pass"] = len(survivors)
    log(f"{len(survivors)} survive the pre-filter:", ", ".join(f"{m['sym']}(${m['mc'] / 1000:.0f}K)" for m in survivors))

    # deep check, best-looking first (newer, smaller, stronger buy ratio)
    log("heartbeat: phase=deep")
    survivors.sort(key=lambda m: -(0.4 * (1 - min(m["age_min"], 360) / 360) + 0.3 * (1 - m["mc"] / MC_MAX)
                                   + 0.3 * min(m["b1"] / max(m["s1"], 1), 3) / 3))
    passed = []
    for m in survivors[:MAX_DEEP_CHECKS]:
        if over_budget():
            log("time budget reached, skipping remaining deep checks")
            break
        try:
            verdict, why, info = safety_analyze(m)
            time.sleep(0.5)
            prev = state["checked"].get(m["ca"]) or {}
            if verdict == "pass":
                ph = prev.get("holders")
                if ph and info.get("holders") and info["holders"] < ph * 0.95:
                    verdict, why = "soft", f"holders falling ({ph} -> {info['holders']})"
            if verdict == "pass" and m.get("ca") not in PAID_X:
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
                decisionlog.record(m.get("lane") or "main", m["ca"], m.get("sym"), "fail", why)
        except Exception as exc:
            log("heartbeat: coin error", m.get("sym"), type(exc).__name__)
    summary["deep_pass"] = len(passed)

    try:
        import dex_paid
        dex_paid.mark_passed(passed, getter=get_json)
    except Exception as exc:
        log("dex paid check skipped:", type(exc).__name__)
    passed.sort(key=lambda t: -rank_score(t[0], t[1], t[2].get("holders"), t[2].get("ts")))
    if passed:
        for m, info, _ in passed:
            log(f"PASSED {m['sym']} ${m['mc'] / 1000:.0f}K age {m['age_min']:.0f}m "
                f"sells {m['s1']:.0f} source {m.get('source')}")
    else:
        log("PASSED none")
    posted = 0
    for m, info, _ in passed:
        try:
            if m["ca"] in (state.get("alerted") or {}) and not m.get("lane_tag"):
                allow, why = narratives.should_alert(state, m["ca"], m)
                if not allow:
                    log(f"skip {m.get('sym')}: {why}")
                    continue
            if m["ca"] in X_HITS:
                m["source"] = "x"
            elif not m.get("source"):
                m["source"] = "fresh"
            if deliver_alert(state, token, chat_id, m, info):
                posted += 1
        except Exception as exc:
            log("heartbeat: coin error", m.get("sym"), type(exc).__name__)
    summary["posted"] = posted
    for m, why in blocked:
        log(f"BLOCKED {m['sym']} ${m['mc'] / 1000:.0f}K: {why}")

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
    log("heartbeat: phase=lanes")
    lane_deadline = T0 + RUN_BUDGET_SECONDS + 75
    try:
        import phantom_signal
        posted_any = summary["posted"] or summary.get("dex_posted")
        phantom_signal.run(
            state, token, chat_id, DRY_RUN,
            search=not posted_any, deadline=lane_deadline,
        )
    except Exception as exc:
        log("phantom error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import early_runner
        early_runner.run(state, token, chat_id, DRY_RUN, deadline=lane_deadline + 40)
    except Exception as exc:
        log("early error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import big_runner
        big_runner.run(
            state, sys.modules[__name__], token, chat_id, DRY_RUN,
            deadline=lane_deadline + 95,
        )
    except Exception as exc:
        log("Big Runner error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import sol_early_trending
        import source_scorecard
        sol_early_trending.run(
            state, sys.modules[__name__], token, chat_id, DRY_RUN,
            deadline=lane_deadline + 55,
        )
        source_scorecard.refresh(
            state,
            price_fn=lambda cas: sol_early_trending.price_lookup(
                sys.modules[__name__], cas,
                {ca: (rec or {}).get("chain") for ca, rec in (state.get("alerted") or {}).items()},
            ),
            printer=log,
        )
    except Exception as exc:
        log("SOL Early Trending error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import terminal_wallets
        terminal_wallets.run(
            state, sys.modules[__name__], token, chat_id, DRY_RUN,
            deadline=lane_deadline + 70,
        )
    except Exception as exc:
        log("Terminal wallets error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import extra_sources
        extra_sources.run(
            state, sys.modules[__name__], token, chat_id, DRY_RUN,
            deadline=lane_deadline + 110,
        )
    except Exception as exc:
        log("extra sources error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import tg_channels
        tg_channels.run(
            state, sys.modules[__name__], token, chat_id, DRY_RUN,
            deadline=lane_deadline + 125,
        )
    except Exception as exc:
        log("telegram channels error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import x_watch
        x_watch.run(
            state, sys.modules[__name__], token, chat_id, DRY_RUN,
            deadline=time.time() + 45,
        )
        import source_scorecard
        import sol_early_trending as _sol_early_refresh
        source_scorecard.refresh(
            state,
            price_fn=lambda cas: _sol_early_refresh.price_lookup(
                sys.modules[__name__], cas,
                {ca: (rec or {}).get("chain") for ca, rec in (state.get("alerted") or {}).items()},
            ),
            printer=log,
        )
    except Exception as exc:
        log("x_watch error:", redact(f"{type(exc).__name__}: {exc}", token))
    try:
        import sol_early_trending as _sol_early
        statsbook.track_open_prices(
            state,
            lambda cas: _sol_early.price_lookup(
                sys.modules[__name__], cas,
                {ca: (rec or {}).get("chain") for ca, rec in (state.get("alerted") or {}).items()},
            ),
        )
        statsbook.refresh(state)
    except Exception as exc:
        log("stats error:", type(exc).__name__)
    try:
        decisionlog.flush()
    except Exception as exc:
        log("decision log error:", type(exc).__name__)
    warnings = narratives.record_scan_health(state, report=rep, x_failed=X_SEARCH_FAILED)
    narratives.emit_health(warnings, printer=lambda *a: log(*a), actions=os.environ.get("GITHUB_ACTIONS") == "true")
    log("summary:", json.dumps(summary), "| http:", json.dumps(STATS))
    log("heartbeat: phase=persist")
    persist(state, token, chat_id, summary.get("candidates"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # never leak a token through a traceback; keep the job green so state is still committed
        tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        log("heartbeat: FAIL", redact(f"{type(e).__name__}: {e}", tok))
        _persist_live("crash")
        sys.exit(1)

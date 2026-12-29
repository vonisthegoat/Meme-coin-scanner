"""Early narrative and catalyst detection. No AI. Called from scanner.main().

Watches X (when credentials exist) plus Elon/Trump posts already stored by the
watcher. Extracts phrases, tracks attention across scans, and looks up Solana
tokens. A token is verified-linked only with a concrete connection created
after the original post. Name similarity alone is never enough.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
WATCHER_DIR = os.path.join(HERE, "watcher")
if WATCHER_DIR not in sys.path:
    sys.path.insert(0, WATCHER_DIR)

import keywords as watch_keywords  # noqa: E402

CLOCK_SKEW_SEC = 180
NARRATIVE_KEEP_SEC = 48 * 3600
TRACK_KEEP_SEC = 24 * 3600
TRACK_HISTORY = 24
NARRATIVE_HISTORY = 24
MAX_NARRATIVES = 80
MAX_TRACKED = 400
QUERIES_PER_SCAN = 2
SEARCH_TERMS_PER_SCAN = 6
EARLY_MC_AIM = 100_000
# Coins without a tweet, retweet, or major catalyst may alert only at or under this MC.
NON_CATALYST_MAX_MC = float(os.environ.get("NON_CATALYST_MAX_MC", "100000"))
# Untweeted coins must match this early-runner breakout profile.
UNTWEETED_MIN_C1 = 50.0
UNTWEETED_MIN_C5 = 0.0
UNTWEETED_MIN_V1 = 40_000.0
UNTWEETED_MIN_V1_MC_RATIO = 0.6
UNTWEETED_MIN_TRADES_H1 = 150.0
UNTWEETED_MIN_BUY_SELL = 1.25
UNTWEETED_MIN_LIQ = 10_000.0
UNTWEETED_MIN_LIQ_MC_RATIO = 0.15
DEAD_CAT_PEAK_MC = 150_000.0
DEAD_CAT_DRAWDOWN = 0.5
# Set by the scanner after the X search. When X is down, tweet/catalyst gates
# must not reject a coin that already passed market and safety checks.
X_DATA_UNAVAILABLE = False
PEAK_MC_KEEP_SEC = 48 * 3600
MAX_PEAK_MC = 2_000
PUMP_CURVE_DEXES = {"pumpfun", "pump-fun", "pump_fun"}
PUMP_GRADUATED_DEXES = {"pumpswap", "pump-fun-amm", "pump_fun_amm"}
RISKY_PUMP_MAX_LIQ = float(os.environ.get("RISKY_PUMP_MAX_LIQ", "20000"))
GAP_WARN_SEC = 8 * 60
MEANINGFUL_MC = 1.25
MEANINGFUL_LIQ = 1.30
MEANINGFUL_VOL = 1.50
MEANINGFUL_HOLDERS = 1.20
MEANINGFUL_VIEWS = 1.50

# Rotating recent-search queries. Replies stay in; retweets are excluded.
NARRATIVE_QUERIES = (
    '(bitcoin OR btc) (announce OR announcement OR ETF OR reserve) -is:retweet lang:en',
    '(elon OR musk OR bezos OR zuckerberg OR "bill gates") (said OR announced OR posted OR launching) -is:retweet lang:en',
    '(celebrity OR singer OR actor) (announced OR launching OR dropping) (coin OR token OR merch) -is:retweet lang:en',
    '("new AI" OR wearable OR "neural band" OR "ai pin" OR "ai glasses") -is:retweet lang:en',
    '(launching OR unveiled OR "just announced") (app OR gadget OR device OR model) -is:retweet lang:en',
    '(viral OR trending) (meme OR phrase OR trend) -is:retweet lang:en',
)

CELEB_TICKERS = frozenset({
    "elon", "musk", "trump", "btc", "bitcoin", "doge", "openai", "tesla",
})
IMPERSONATOR_MARKS = ("official", "real", "inu", "elon", "trump")

_STATUS_RE = re.compile(
    r"(?:x|twitter|fxtwitter|vxtwitter)\.com/(?:i/web/|[^/\s]+/)?status/(\d+)",
    re.I,
)
_HANDLE_RE = re.compile(
    r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})(?:/|$|\?)",
    re.I,
)
_CA_RE = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")


def _now():
    return time.time()


def _iso(ts):
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return ""
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _num(value, default=None):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def ensure_state(state):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(state.get("narratives"), dict):
        state["narratives"] = {}
    if not isinstance(state.get("tracked"), dict):
        state["tracked"] = {}
    if not isinstance(state.get("peak_mc"), dict):
        state["peak_mc"] = {}
    if not isinstance(state.get("scan_health"), dict):
        state["scan_health"] = {
            "last_scan_at": None,
            "missed_scans": 0,
            "gaps": [],
            "api_failures": {},
            "x_search_failures": 0,
            "history": [],
        }
    health = state["scan_health"]
    if not isinstance(health.get("api_failures"), dict):
        health["api_failures"] = {}
    if not isinstance(health.get("gaps"), list):
        health["gaps"] = []
    if not isinstance(health.get("history"), list):
        health["history"] = []
    return state


def extract_terms(text):
    return watch_keywords.extract_narrative_terms(text)


def phrase_variants(phrase):
    return watch_keywords.phrase_variants(phrase)


def terms_match_token(sym, name, terms):
    return watch_keywords.terms_match_token(sym, name, terms)


def topic_key(phrase):
    compact = re.sub(r"[^a-z0-9]", "", str(phrase or "").lower())
    return compact[:48]


def social_urls(pair):
    """Every DexScreener social and website URL on a pair."""
    urls = []
    info = pair.get("info") if isinstance(pair, dict) else {}
    if not isinstance(info, dict):
        info = {}
    for row in info.get("socials") or []:
        if isinstance(row, dict) and isinstance(row.get("url"), str):
            urls.append(row["url"])
        elif isinstance(row, str):
            urls.append(row)
    for row in info.get("websites") or []:
        if isinstance(row, dict) and isinstance(row.get("url"), str):
            urls.append(row["url"])
        elif isinstance(row, str):
            urls.append(row)
    for key in ("twitter", "telegram", "website"):
        val = pair.get(key) if isinstance(pair, dict) else None
        if isinstance(val, str) and val:
            urls.append(val)
    return urls


def _status_id(url):
    match = _STATUS_RE.search(str(url or ""))
    return match.group(1) if match else ""


def _handle_from_url(url):
    match = _HANDLE_RE.search(str(url or ""))
    if not match:
        return ""
    handle = match.group(1)
    if handle.lower() in ("i", "intent", "share", "search", "home"):
        return ""
    return handle


def socials_link_source(pair, narrative):
    """DexScreener socials/website point at the source post or the author."""
    post_id = str((narrative or {}).get("post_id") or "")
    author = str((narrative or {}).get("author") or "").lstrip("@").lower()
    source_url = str((narrative or {}).get("original_url") or "")
    for url in social_urls(pair):
        if post_id and _status_id(url) == post_id:
            return True
        if source_url and source_url.rstrip("/") in url:
            return True
        handle = _handle_from_url(url).lower()
        if author and handle and handle == author:
            return True
    return False


def ca_in_source(ca, narrative):
    blob = " ".join([
        str((narrative or {}).get("text") or ""),
        str((narrative or {}).get("replies_text") or ""),
        " ".join((narrative or {}).get("cas") or []),
    ])
    return bool(ca) and ca in blob


def created_after_post(created_ms, published_at, skew=CLOCK_SKEW_SEC):
    created = _num(created_ms)
    published = _num(published_at)
    if created is None or published is None:
        return False
    if created > 10_000_000_000:
        created = created / 1000.0
    return created + 0.0 >= published - float(skew)


def looks_impersonator(sym, name, narrative=None, pair=None):
    """Ticker or name copies a famous account without linking to that account."""
    token = f"{sym or ''} {name or ''}".lower()
    compact_sym = re.sub(r"[^a-z0-9]", "", str(sym or "").lower())
    famous = compact_sym in CELEB_TICKERS or any(mark in token for mark in ("elon", "trump", "official"))
    if narrative:
        phrase = str(narrative.get("phrase") or "").lower()
        author = str(narrative.get("author") or "").lstrip("@").lower()
        if phrase and phrase in CELEB_TICKERS:
            famous = True
        if author and compact_sym == author:
            famous = True
    if not famous:
        return False
    if pair is not None and narrative is not None and socials_link_source(pair, narrative):
        return False
    if pair is not None and narrative is not None and ca_in_source(
        ((pair.get("baseToken") or {}).get("address") if isinstance(pair, dict) else "") or "",
        narrative,
    ):
        return False
    return True


def exact_ticker_phrase_match(sym, name, narrative):
    phrase = str((narrative or {}).get("phrase") or "")
    variants = list((narrative or {}).get("variants") or []) or phrase_variants(phrase)
    variants.append(phrase)
    compact_sym = re.sub(r"[^a-z0-9]", "", str(sym or "").lower())
    compact_name = re.sub(r"[^a-z0-9]", "", str(name or "").lower())
    for item in variants:
        compact = re.sub(r"[^a-z0-9]", "", str(item or "").lower())
        if compact and (compact_sym == compact or compact_name == compact):
            return True
    return False


def verify_link(narrative, pair, replies_text=""):
    """Return (verified, why). Unverified matches must not claim the tweet inspired the coin."""
    narrative = dict(narrative or {})
    if replies_text:
        narrative["replies_text"] = (narrative.get("replies_text") or "") + "\n" + replies_text
    pair = pair or {}
    base = pair.get("baseToken") if isinstance(pair.get("baseToken"), dict) else {}
    ca = str(base.get("address") or pair.get("ca") or "")
    sym = str(base.get("symbol") or pair.get("sym") or "")
    name = str(base.get("name") or pair.get("name") or "")
    created = pair.get("pairCreatedAt") or pair.get("created_ms")
    published = narrative.get("published_at")
    if not created_after_post(created, published):
        return False, "token was not created after the original post"
    if looks_impersonator(sym, name, narrative, pair) and not (
        socials_link_source(pair, narrative) or ca_in_source(ca, narrative)
    ):
        return False, "impersonator"
    if socials_link_source(pair, narrative):
        return True, "DexScreener socials link to the source post or author"
    if ca_in_source(ca, narrative):
        return True, "contract address appears in the source post or replies"
    if exact_ticker_phrase_match(sym, name, narrative) and not looks_impersonator(sym, name, narrative, pair):
        return True, "exact ticker and narrative phrase match, created after the post"
    return False, "name similarity is not a verified connection"


def why_created_sentence(narrative, verified, why=""):
    if not verified or not isinstance(narrative, dict):
        return "Unknown"
    phrase = narrative.get("phrase") or "this topic"
    author = narrative.get("author") or "an account"
    handle = author if str(author).startswith("@") else f"@{author}" if author else "an account"
    if why:
        return f"Created after {handle} posted about {phrase}."
    return f"Created after {handle} posted about {phrase}."


def _history_point(now, views=None, likes=None, reposts=None, mentions=None, authors=None):
    return {
        "ts": now,
        "views": views,
        "likes": likes,
        "reposts": reposts,
        "mentions": mentions,
        "authors": authors,
    }


def ingest_post(state, post, now=None):
    """Store or refresh narratives extracted from one post. Returns topic keys."""
    ensure_state(state)
    now = now if now is not None else _now()
    text = str((post or {}).get("text") or "")
    terms = extract_terms(text)
    if not terms:
        return []
    post_id = str(post.get("post_id") or post.get("id") or "")
    author = str(post.get("author") or post.get("handle") or post.get("who") or "").lstrip("@")
    url = str(post.get("url") or post.get("original_url") or "")
    published = _num(post.get("published_at") or post.get("posted_at") or post.get("created_at"))
    if published is None:
        published = now
    views = _num(post.get("views"))
    likes = _num(post.get("likes"))
    reposts = _num(post.get("reposts"))
    cas = list(post.get("cas") or [])
    for ca in _CA_RE.findall(text):
        if ca not in cas:
            cas.append(ca)
    keys = []
    primary = terms[0]
    key = topic_key(primary) or topic_key(post_id)
    if not key:
        return []
    book = state["narratives"]
    rec = book.get(key)
    if not isinstance(rec, dict):
        rec = {
            "topic": key,
            "phrase": primary,
            "variants": [],
            "original_url": url,
            "post_id": post_id,
            "author": author,
            "published_at": published,
            "first_seen_at": now,
            "text": text[:500],
            "cas": cas,
            "replies_text": str(post.get("replies_text") or "")[:1000],
            "history": [],
        }
        book[key] = rec
    variants = []
    seen = set()
    for term in terms:
        for item in phrase_variants(term):
            low = item.lower()
            if low not in seen:
                seen.add(low)
                variants.append(item)
    rec["variants"] = variants[:24]
    rec["phrase"] = rec.get("phrase") or primary
    if url and not rec.get("original_url"):
        rec["original_url"] = url
    if post_id and not rec.get("post_id"):
        rec["post_id"] = post_id
    if author and not rec.get("author"):
        rec["author"] = author
    if text:
        rec["text"] = text[:500]
    for ca in cas:
        if ca not in rec.setdefault("cas", []):
            rec["cas"].append(ca)
    if post.get("replies_text"):
        rec["replies_text"] = str(post.get("replies_text"))[:1000]
    mentions = int(_num(post.get("mentions"), 1) or 1)
    authors = int(_num(post.get("authors"), 1) or 1)
    hist = rec.setdefault("history", [])
    hist.append(_history_point(now, views, likes, reposts, mentions, authors))
    del hist[:-NARRATIVE_HISTORY]
    rec["last_seen_at"] = now
    rec["growing"] = narrative_growing(rec)
    rec["active"] = True
    keys.append(key)
    _prune_narratives(state, now)
    return keys


def narrative_growing(rec):
    hist = [row for row in (rec.get("history") or []) if isinstance(row, dict)]
    if len(hist) < 2:
        views = _num((hist[-1] if hist else {}).get("views"), 0) or 0
        return views >= 500 or bool(rec.get("cas"))
    prev, last = hist[-2], hist[-1]
    for key, factor in (("views", 1.2), ("likes", 1.2), ("reposts", 1.2), ("mentions", 1.15), ("authors", 1.15)):
        a, b = _num(prev.get(key)), _num(last.get(key))
        if a is not None and b is not None and a > 0 and b >= a * factor:
            return True
        if a is not None and b is not None and b > a:
            return True
    return False


def _prune_narratives(state, now):
    book = state.get("narratives") or {}
    drop = []
    for key, rec in book.items():
        if not isinstance(rec, dict):
            drop.append(key)
            continue
        seen = _num(rec.get("last_seen_at") or rec.get("first_seen_at"), 0) or 0
        if now - seen > NARRATIVE_KEEP_SEC:
            drop.append(key)
    for key in drop:
        book.pop(key, None)
    if len(book) > MAX_NARRATIVES:
        oldest = sorted(book.items(), key=lambda item: _num((item[1] or {}).get("last_seen_at"), 0) or 0)
        for key, _rec in oldest[: len(book) - MAX_NARRATIVES]:
            book.pop(key, None)


def load_watcher_posts(path=None):
    """Elon/Trump posts already stored by the watcher. Missing file is empty."""
    target = path or os.path.join(WATCHER_DIR, "state.json")
    try:
        with open(target) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    posts = []
    for watch in (data.get("watches") or []) if isinstance(data, dict) else []:
        if not isinstance(watch, dict):
            continue
        posts.append({
            "post_id": str(watch.get("id") or ""),
            "author": "elonmusk" if "elon" in str(watch.get("who") or "").lower() or watch.get("source") == "elon"
            else "realdonaldtrump" if "trump" in str(watch.get("who") or "").lower() or watch.get("source") == "trump"
            else str(watch.get("who") or ""),
            "who": watch.get("who") or "",
            "text": watch.get("text") or "",
            "url": watch.get("url") or "",
            "published_at": watch.get("posted_at"),
            "source": watch.get("source") or "",
        })
    return posts


def next_queries(state, count=QUERIES_PER_SCAN):
    ensure_state(state)
    try:
        idx = int(state.get("narrative_query_idx") or 0)
    except (TypeError, ValueError):
        idx = 0
    chosen = []
    n = len(NARRATIVE_QUERIES)
    for i in range(max(1, min(int(count), n))):
        chosen.append(NARRATIVE_QUERIES[(idx + i) % n])
    state["narrative_query_idx"] = (idx + len(chosen)) % n
    return chosen


def growing_narratives(state):
    ensure_state(state)
    rows = []
    for rec in (state.get("narratives") or {}).values():
        if isinstance(rec, dict) and (rec.get("growing") or rec.get("active")):
            rows.append(rec)
    rows.sort(key=lambda rec: _num(rec.get("last_seen_at"), 0) or 0, reverse=True)
    return rows


def search_terms_for(state, limit=SEARCH_TERMS_PER_SCAN):
    terms = []
    seen = set()
    for rec in growing_narratives(state):
        for item in [rec.get("phrase")] + list(rec.get("variants") or []):
            key = str(item or "").strip().lower()
            if not key or key in seen or len(key) < 2:
                continue
            seen.add(key)
            terms.append(str(item).strip())
            if len(terms) >= limit:
                return terms
    return terms


def match_pair_to_narratives(pair, state):
    """Best narrative for a pair. verified is False when the link is only a name."""
    ensure_state(state)
    best = None
    for rec in (state.get("narratives") or {}).values():
        if not isinstance(rec, dict):
            continue
        base = pair.get("baseToken") if isinstance(pair.get("baseToken"), dict) else {}
        sym = base.get("symbol") or pair.get("sym") or ""
        name = base.get("name") or pair.get("name") or ""
        ca = base.get("address") or pair.get("ca") or ""
        related = (
            terms_match_token(sym, name, [rec.get("phrase")] + list(rec.get("variants") or []))
            or ca_in_source(ca, rec)
            or socials_link_source(pair, rec)
        )
        if not related:
            continue
        verified, why = verify_link(rec, pair)
        row = {
            "narrative": rec,
            "verified": verified,
            "why": why,
            "why_created": why_created_sentence(rec, verified, why),
        }
        if best is None or (verified and not best["verified"]):
            best = row
        if verified:
            return row
    return best


def organic_buying(metrics):
    b1 = _num((metrics or {}).get("b1"), 0) or 0
    s1 = _num((metrics or {}).get("s1"), 0) or 0
    b5 = _num((metrics or {}).get("b5"), 0) or 0
    s5 = _num((metrics or {}).get("s5"), 0) or 0
    if s1 > 0 and b1 > s1:
        return True
    if s5 > 0 and b5 > s5:
        return True
    if b5 >= 8 and b5 > s5:
        return True
    return False


def has_socials(metrics, pair=None):
    socials = (metrics or {}).get("socials") if isinstance((metrics or {}).get("socials"), dict) else {}
    if socials.get("twitter") or socials.get("telegram") or socials.get("website"):
        return True
    if (metrics or {}).get("has_social"):
        return True
    if pair is not None and social_urls(pair):
        return True
    links = (metrics or {}).get("social_links") or []
    return bool(links)


def tweet_reason_ok(metrics):
    views = _num((metrics or {}).get("tweet_views"))
    if views is not None and views > 0:
        return True
    if (metrics or {}).get("tweet_url") and (metrics or {}).get("big_fresh"):
        return True
    followers = _num((metrics or {}).get("tweet_followers"))
    if (metrics or {}).get("tweet_url") and followers is not None and followers >= 20_000:
        return True
    if (metrics or {}).get("source") == "x" and (metrics or {}).get("tweet_url"):
        return True
    return False


def elon_trump_reason(metrics, state=None):
    blob = " ".join([
        str((metrics or {}).get("name") or ""),
        str((metrics or {}).get("sym") or ""),
        str((metrics or {}).get("tweet_handle") or ""),
        str((metrics or {}).get("tweet_text") or ""),
        str((metrics or {}).get("lane_tag") or ""),
        str((metrics or {}).get("entry_reason") or ""),
    ]).lower()
    if any(word in blob for word in ("elon", "musk", "trump")):
        return True
    handle = str((metrics or {}).get("tweet_handle") or "").lower()
    if handle in ("elonmusk", "realdonaldtrump"):
        return True
    return False


def takeover_reason(metrics):
    sources = (metrics or {}).get("sources") or []
    if isinstance(sources, str):
        sources = [sources]
    if (metrics or {}).get("source") in ("dex_takeovers", "takeover"):
        return True
    return "dex_takeovers" in sources or (metrics or {}).get("takeover") is True


def burst_reason(metrics, info=None):
    if (metrics or {}).get("burst") is True:
        holders_ok = True
        if isinstance(info, dict) and info.get("top_wallet") is not None:
            holders_ok = _num(info.get("top_wallet"), 99) <= 5.0
        return holders_ok
    return False


def _reason_mc(metrics, pair=None):
    """Market cap used by the non-catalyst cap. Prefer metrics, then the pair."""
    mc = _num((metrics or {}).get("mc"))
    if mc is None and isinstance(pair, dict):
        mc = _num(pair.get("marketCap") or pair.get("fdv"))
    return mc


def _coin_ca(metrics, pair=None):
    ca = str((metrics or {}).get("ca") or "")
    if ca:
        return ca
    if isinstance(pair, dict):
        base = pair.get("baseToken") if isinstance(pair.get("baseToken"), dict) else {}
        return str(base.get("address") or pair.get("ca") or "")
    return ""


def _coin_dex(metrics, pair=None):
    """Dex id from metrics, then the pair."""
    dex = (metrics or {}).get("dex") or (metrics or {}).get("dexId")
    if not dex and isinstance(pair, dict):
        dex = pair.get("dexId") or pair.get("dex")
    return str(dex or "").lower().strip()


def _coin_liq(metrics, pair=None):
    """USD liquidity from metrics, then the pair. Missing stays None."""
    liq = _num((metrics or {}).get("liq"))
    if liq is None:
        liq = _num((metrics or {}).get("liquidity"))
    if liq is None and isinstance(pair, dict):
        raw = pair.get("liquidity")
        if isinstance(raw, dict):
            liq = _num(raw.get("usd"))
        else:
            liq = _num(raw)
        if liq is None:
            liq = _num(pair.get("liq"))
    return liq


def risky_pumpfun(metrics, pair=None):
    """True for bonding-curve, early-lane, or thin-liquidity pump.fun origin coins."""
    metrics = metrics or {}
    dex = _coin_dex(metrics, pair)
    if dex in PUMP_CURVE_DEXES:
        return True
    if str(metrics.get("lane") or "").lower() == "early":
        return True
    ca = _coin_ca(metrics, pair)
    pump_origin = (
        ca.endswith("pump")
        or dex in PUMP_CURVE_DEXES
        or dex in PUMP_GRADUATED_DEXES
    )
    if not pump_origin:
        return False
    liq = _coin_liq(metrics, pair)
    return liq is None or liq < RISKY_PUMP_MAX_LIQ


def _non_catalyst_mc_block(metrics, pair, matched):
    """Block socials/burst/lane organic buying once MC is above the early cap."""
    mc = _reason_mc(metrics, pair)
    if mc is not None and mc > NON_CATALYST_MAX_MC:
        return False, f"mc ${mc:,.0f} above non-catalyst cap ${NON_CATALYST_MAX_MC:,.0f} (needs tweet/catalyst)", matched
    return None


def _runner_field(metrics, pair, keys, pair_value=None):
    """Prefer explicit runner keys, then older aliases, then the pair. None means missing."""
    metrics = metrics if isinstance(metrics, dict) else {}
    for key in keys:
        if key in metrics:
            return _num(metrics.get(key))
    return pair_value


def _peak_entry_mc(entry):
    if isinstance(entry, dict):
        return _num(entry.get("mc"))
    return _num(entry)


def _prune_peak_mc(state, now):
    book = state.get("peak_mc") or {}
    drop = []
    for ca, entry in book.items():
        ts = _num(entry.get("ts") if isinstance(entry, dict) else None, 0) or 0
        if ts and now - ts > PEAK_MC_KEEP_SEC:
            drop.append(ca)
        elif _peak_entry_mc(entry) is None:
            drop.append(ca)
    for ca in drop:
        book.pop(ca, None)
    if len(book) > MAX_PEAK_MC:
        oldest = sorted(
            book.items(),
            key=lambda item: _num((item[1] or {}).get("ts") if isinstance(item[1], dict) else 0, 0) or 0,
        )
        for ca, _entry in oldest[: len(book) - MAX_PEAK_MC]:
            book.pop(ca, None)


def note_peak_mc(state, ca, mc, now=None):
    """Remember the highest market cap seen for a coin so dead-cat bounces can be blocked."""
    if not isinstance(state, dict):
        return None
    ensure_state(state)
    mc = _num(mc)
    if not ca or mc is None:
        return _peak_entry_mc((state.get("peak_mc") or {}).get(ca))
    now = now if now is not None else _now()
    book = state["peak_mc"]
    prev = _peak_entry_mc(book.get(ca))
    peak = mc if prev is None else max(prev, mc)
    book[ca] = {"mc": peak, "ts": now}
    rec = (state.get("tracked") or {}).get(ca)
    if isinstance(rec, dict):
        rec_peak = _num(rec.get("peak_mc"))
        rec["peak_mc"] = peak if rec_peak is None else max(rec_peak, peak)
    _prune_peak_mc(state, now)
    return peak


def _peak_mc_for(metrics, state, pair, ca, current_mc):
    peaks = []
    for key in ("peak_mc", "mc_high", "high_mc"):
        val = _num((metrics or {}).get(key))
        if val is not None:
            peaks.append(val)
    if isinstance(pair, dict):
        for key in ("peak_mc", "mc_high", "high_mc"):
            val = _num(pair.get(key))
            if val is not None:
                peaks.append(val)
    if isinstance(state, dict) and ca:
        stored = _peak_entry_mc((state.get("peak_mc") or {}).get(ca))
        if stored is not None:
            peaks.append(stored)
        rec = (state.get("tracked") or {}).get(ca)
        if isinstance(rec, dict):
            val = _num(rec.get("peak_mc"))
            if val is not None:
                peaks.append(val)
            for row in rec.get("history") or []:
                if isinstance(row, dict):
                    val = _num(row.get("mc"))
                    if val is not None:
                        peaks.append(val)
        stats_open = ((state.get("alert_stats") or {}).get("open") or {})
        stats_rec = stats_open.get(ca) if isinstance(stats_open, dict) else None
        if isinstance(stats_rec, dict):
            val = _num(stats_rec.get("peak_mc"))
            if val is not None:
                peaks.append(val)
    if current_mc is not None:
        peaks.append(current_mc)
    return max(peaks) if peaks else None


def untweeted_runner_profile(metrics, state=None, pair=None):
    """Strict breakout gate for coins with no tweet, retweet, or major catalyst.

    Returns (ok, why). Missing momentum, volume, trade, liquidity, or MC fields
    fail closed. Tweeted and catalyst coins must not be sent through this gate.
    """
    metrics = metrics if isinstance(metrics, dict) else {}
    pair = pair if isinstance(pair, dict) else {}
    state = state if isinstance(state, dict) else {}
    ca = _coin_ca(metrics, pair)
    pc = pair.get("priceChange") if isinstance(pair.get("priceChange"), dict) else {}
    vol = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    tx = pair.get("txns") if isinstance(pair.get("txns"), dict) else {}
    tx_h1 = tx.get("h1") if isinstance(tx.get("h1"), dict) else {}
    tx_m5 = tx.get("m5") if isinstance(tx.get("m5"), dict) else {}

    c1 = _runner_field(metrics, pair, ("c1", "h1"), _num(pc.get("h1")))
    c5 = _runner_field(metrics, pair, ("c5", "m5"), _num(pc.get("m5")))
    v1 = _runner_field(metrics, pair, ("v1", "vol1h"), _num(vol.get("h1")))
    mc = _runner_field(
        metrics, pair, ("mc",),
        _num(pair.get("marketCap") or pair.get("fdv")),
    )
    liq = _runner_field(metrics, pair, ("liq", "liquidity"), _coin_liq({}, pair))
    b1 = _runner_field(metrics, pair, ("b1",), _num(tx_h1.get("buys")))
    s1 = _runner_field(metrics, pair, ("s1",), _num(tx_h1.get("sells")))
    b5 = _runner_field(metrics, pair, ("b5",), _num(tx_m5.get("buys")))
    s5 = _runner_field(metrics, pair, ("s5",), _num(tx_m5.get("sells")))

    missing = [
        name for name, value in (
            ("c1", c1), ("c5", c5), ("v1", v1), ("mc", mc), ("liq", liq),
            ("b1", b1), ("s1", s1), ("b5", b5), ("s5", s5),
        )
        if value is None
    ]
    if missing:
        return False, "untweeted runner missing " + ", ".join(missing)

    if isinstance(state, dict) and ca:
        note_peak_mc(state, ca, mc)
    peak = _peak_mc_for(metrics, state, pair, ca, mc)
    if peak is not None and peak >= DEAD_CAT_PEAK_MC and mc <= peak * DEAD_CAT_DRAWDOWN:
        return False, (
            f"dead-cat bounce: mc ${mc:,.0f} is down 50%+ from peak ${peak:,.0f}"
        )

    if mc > NON_CATALYST_MAX_MC:
        return False, f"mc ${mc:,.0f} above non-catalyst cap ${NON_CATALYST_MAX_MC:,.0f} (needs tweet/catalyst)"
    if c1 < UNTWEETED_MIN_C1:
        return False, f"untweeted 1h change {c1:+.0f}% < +{UNTWEETED_MIN_C1:.0f}%"
    if c5 < UNTWEETED_MIN_C5:
        return False, f"untweeted 5m change {c5:+.0f}% is red"
    if b5 < s5:
        return False, f"untweeted 5m buys {b5:.0f} < sells {s5:.0f}"
    if v1 < UNTWEETED_MIN_V1:
        return False, f"untweeted 1h volume ${v1:,.0f} < ${UNTWEETED_MIN_V1:,.0f}"
    if v1 < UNTWEETED_MIN_V1_MC_RATIO * mc:
        return False, (
            f"untweeted 1h volume ${v1:,.0f} < {UNTWEETED_MIN_V1_MC_RATIO:.1f}x MC ${mc:,.0f}"
        )
    trades = b1 + s1
    if trades < UNTWEETED_MIN_TRADES_H1:
        return False, f"untweeted 1h trades {trades:.0f} < {UNTWEETED_MIN_TRADES_H1:.0f}"
    if b1 < UNTWEETED_MIN_BUY_SELL * max(s1, 1):
        return False, (
            f"untweeted 1h buys/sells {b1 / max(s1, 1):.2f} < {UNTWEETED_MIN_BUY_SELL:.2f}"
        )
    if liq < UNTWEETED_MIN_LIQ:
        return False, f"untweeted liquidity ${liq:,.0f} < ${UNTWEETED_MIN_LIQ:,.0f}"
    if liq < UNTWEETED_MIN_LIQ_MC_RATIO * mc:
        return False, (
            f"untweeted liquidity ${liq:,.0f} < {UNTWEETED_MIN_LIQ_MC_RATIO:.0%} of MC ${mc:,.0f}"
        )
    return True, "untweeted early-runner breakout"


def set_x_data_unavailable(flag):
    """Remember whether this run could read X. Tests leave the default False."""
    global X_DATA_UNAVAILABLE
    X_DATA_UNAVAILABLE = bool(flag)


def x_data_unavailable():
    return bool(X_DATA_UNAVAILABLE)


def _require_untweeted_runner(metrics, state, pair, matched, pass_why):
    """Apply the MC cap and runner profile to a non-tweeted path."""
    if x_data_unavailable():
        # X being down skips the tweet requirement only. Momentum and the runner
        # profile still have to pass. Nothing is labeled best-of-hour.
        ok, why = untweeted_runner_profile(metrics, state, pair)
        if not ok:
            import runner
            rok, rwhy = runner.check(metrics, pair=pair)
            if not rok:
                return False, why, matched
        return True, pass_why, matched
    blocked = _non_catalyst_mc_block(metrics, pair, matched)
    if blocked:
        return blocked
    ok, why = untweeted_runner_profile(metrics, state, pair)
    if not ok:
        return False, why, matched
    return True, pass_why, matched


def verifiable_reason(metrics, state=None, pair=None, info=None):
    """Any verifiable reason Devon listed. Zero-evidence junk and impersonators fail.

    Strong catalysts (verified narrative, real tweet/retweet, Elon/Trump)
    stay valid up to the scanner's existing $1.5M cap. Untweeted coins,
    including socials, takeover, burst, and lane organic buying, must match
    the early-runner breakout profile and stay at or under NON_CATALYST_MAX_MC
    (default $100K). Risky pump.fun coins need a verified tweet, verified
    narrative, or Elon/Trump catalyst; socials, burst, takeover, and lane
    organic buying are not enough.
    """
    metrics = metrics or {}
    state = state if isinstance(state, dict) else {}
    ensure_state(state)
    pair = pair or {}
    ca = _coin_ca(metrics, pair)
    note_peak_mc(state, ca, _reason_mc(metrics, pair))
    sym = metrics.get("sym") or ((pair.get("baseToken") or {}).get("symbol") if pair else "")
    name = metrics.get("name") or ((pair.get("baseToken") or {}).get("name") if pair else "")
    matched = match_pair_to_narratives(pair or {
        "baseToken": {"address": metrics.get("ca"), "symbol": sym, "name": name},
        "pairCreatedAt": metrics.get("pair_created_at"),
        "info": {"socials": [{"url": u} for u in (metrics.get("social_links") or [])]},
        "ca": metrics.get("ca"),
        "sym": sym,
        "name": name,
    }, state) if (state.get("narratives") or pair or metrics.get("ca")) else None

    if matched and matched.get("verified"):
        return True, matched.get("why_created") or "verified narrative", matched
    if looks_impersonator(sym, name, (matched or {}).get("narrative"), pair or None):
        if not (matched and matched.get("verified")):
            return False, "impersonator", matched
    if metrics.get("narrative_verified"):
        return True, metrics.get("why_created") or "verified narrative", matched
    if tweet_reason_ok(metrics):
        return True, "tweeted coin with views or a big-account early post", matched
    if elon_trump_reason(metrics, state) and (
        metrics.get("tweet_url") or metrics.get("catalyst_id") or metrics.get("lane") == "elon_trump"
    ):
        return True, "Elon/Trump catalyst", matched
    if str(metrics.get("source") or "") == "sol_early_trending" or str(metrics.get("lane") or "") == "sol_early_trending":
        return True, "SOL Early Trending", matched
    if str(metrics.get("source") or "") == "terminal_wallets" or str(metrics.get("lane") or "") == "terminal_wallets":
        return True, "Terminal wallets", matched
    if x_data_unavailable():
        # Tweet requirement is skipped. Momentum and the runner check are not.
        import runner
        ok, why = runner.check(metrics, pair=pair, info=info)
        if ok:
            if isinstance(metrics, dict):
                metrics["lane"] = "runner"
                metrics["runner"] = True
            return True, "runner", matched
        profile_ok, profile_why = untweeted_runner_profile(metrics, state, pair)
        if profile_ok and organic_buying(metrics):
            return True, "untweeted runner with momentum", matched
        return False, why or profile_why, matched
    if risky_pumpfun(metrics, pair):
        import runner
        ok, why = runner.check(metrics, pair=pair, info=info)
        if ok:
            if isinstance(metrics, dict):
                metrics["lane"] = "runner"
                metrics["runner"] = True
            return True, "runner", matched
        return False, "no verifiable reason: risky pump.fun coin without a tweet/catalyst", matched
    if takeover_reason(metrics):
        return _require_untweeted_runner(
            metrics, state, pair, matched, "community takeover",
        )
    if has_socials(metrics, pair) and organic_buying(metrics):
        return _require_untweeted_runner(
            metrics, state, pair, matched, "DexScreener socials with organic buying",
        )
    if burst_reason(metrics, info):
        return _require_untweeted_runner(
            metrics, state, pair, matched, "verified early trade burst with clean holders",
        )
    # Existing early/phantom lanes already measured organic buying. Keep those
    # posts when the lane itself passed, so alerts do not dry up. Tweet lane
    # still needs a real tweet; organic buying alone is not enough.
    lane = str(metrics.get("lane") or metrics.get("source") or "")
    if lane in ("early", "phantom") and organic_buying(metrics):
        if lane == "early" and (has_socials(metrics, pair) or metrics.get("burst") is True):
            return _require_untweeted_runner(
                metrics, state, pair, matched, "early lane organic buying",
            )
        if lane == "phantom":
            return _require_untweeted_runner(
                metrics, state, pair, matched, "phantom lane organic buying",
            )
    if lane == "tweet" and tweet_reason_ok(metrics):
        return True, "tweet lane", matched
    return False, "no verifiable reason", matched


def attach_narrative_fields(metrics, state, pair=None):
    """Fill tweet/why fields. Unverified stays Unknown."""
    metrics = metrics or {}
    pair = pair or {}
    matched = match_pair_to_narratives(pair or {
        "baseToken": {
            "address": metrics.get("ca"),
            "symbol": metrics.get("sym"),
            "name": metrics.get("name"),
        },
        "pairCreatedAt": metrics.get("pair_created_at"),
        "info": {"socials": [{"type": "twitter", "url": u} for u in (metrics.get("social_links") or [])]},
        "ca": metrics.get("ca"),
        "sym": metrics.get("sym"),
        "name": metrics.get("name"),
    }, state)
    if matched and matched.get("verified"):
        rec = matched["narrative"]
        metrics["narrative_verified"] = True
        metrics["why_created"] = matched["why_created"]
        if rec.get("original_url") and not metrics.get("tweet_url"):
            metrics["tweet_url"] = rec["original_url"]
        if rec.get("author") and not metrics.get("tweet_handle"):
            metrics["tweet_handle"] = rec["author"]
        hist = rec.get("history") or []
        if hist and metrics.get("tweet_views") is None:
            metrics["tweet_views"] = hist[-1].get("views")
        metrics["narrative_topic"] = rec.get("topic")
    else:
        metrics.setdefault("narrative_verified", False)
        if not metrics.get("why_created"):
            if tweet_reason_ok(metrics) and metrics.get("tweet_url"):
                handle = metrics.get("tweet_handle") or "an account"
                metrics["why_created"] = f"Named in a post by @{str(handle).lstrip('@')}."
            elif elon_trump_reason(metrics) and metrics.get("tweet_url"):
                metrics["why_created"] = "Named in an Elon/Trump post."
            else:
                metrics["why_created"] = "Unknown"
    return metrics


def track_coin(state, ca, snapshot, now=None):
    """Remember a discovered or overlooked coin and append this scan's reading."""
    ensure_state(state)
    if not ca:
        return None
    now = now if now is not None else _now()
    book = state["tracked"]
    rec = book.get(ca)
    if not isinstance(rec, dict):
        rec = {
            "ca": ca,
            "first_seen_at": now,
            "mc_at_discovery": _num((snapshot or {}).get("mc")),
            "history": [],
            "alerted": False,
            "kind": (snapshot or {}).get("kind") or "discovered",
        }
        book[ca] = rec
    point = {
        "ts": now,
        "mc": _num((snapshot or {}).get("mc")),
        "liquidity": _num((snapshot or {}).get("liq") or (snapshot or {}).get("liquidity")),
        "volume": _num((snapshot or {}).get("vol1h") or (snapshot or {}).get("volume")),
        "price_change": _num((snapshot or {}).get("h1") or (snapshot or {}).get("price_change")),
        "holders": _num((snapshot or {}).get("holders")),
        "age": _num((snapshot or {}).get("age_min") or (snapshot or {}).get("age")),
        "social_mentions": _num((snapshot or {}).get("social_mentions")),
        "tweet_views": _num((snapshot or {}).get("tweet_views")),
    }
    rec.setdefault("history", []).append(point)
    del rec["history"][:-TRACK_HISTORY]
    rec["last_seen_at"] = now
    rec["last"] = point
    if (snapshot or {}).get("sym"):
        rec["sym"] = snapshot.get("sym")
    if (snapshot or {}).get("name"):
        rec["name"] = snapshot.get("name")
    note_peak_mc(state, ca, point.get("mc"), now=now)
    if (snapshot or {}).get("peak_mc") is not None:
        note_peak_mc(state, ca, (snapshot or {}).get("peak_mc"), now=now)
    _prune_tracked(state, now)
    return rec


def _prune_tracked(state, now):
    book = state.get("tracked") or {}
    drop = [ca for ca, rec in book.items()
            if not isinstance(rec, dict) or now - (_num(rec.get("last_seen_at"), 0) or 0) > TRACK_KEEP_SEC]
    for ca in drop:
        book.pop(ca, None)
    if len(book) > MAX_TRACKED:
        oldest = sorted(book.items(), key=lambda item: _num((item[1] or {}).get("last_seen_at"), 0) or 0)
        for ca, _rec in oldest[: len(book) - MAX_TRACKED]:
            book.pop(ca, None)


def meaningful_update(rec, snapshot=None):
    """True when MC, liquidity, volume, holders, or views jumped since the last alerted reading."""
    if not isinstance(rec, dict):
        return False
    hist = [row for row in (rec.get("history") or []) if isinstance(row, dict)]
    if len(hist) < 2 and snapshot is None:
        return False
    prev = rec.get("alert_snapshot") if isinstance(rec.get("alert_snapshot"), dict) else (hist[-2] if len(hist) >= 2 else None)
    last = snapshot or rec.get("last") or (hist[-1] if hist else None)
    if not isinstance(prev, dict) or not isinstance(last, dict):
        return False

    def jumped(key, factor, floor=0):
        a, b = _num(prev.get(key)), _num(last.get(key) if key in last else last.get({
            "liquidity": "liq", "volume": "vol1h", "price_change": "h1",
        }.get(key, key)))
        if a is None or b is None:
            return False
        if a <= 0:
            return b >= floor and b > 0
        return b >= a * factor

    return (
        jumped("mc", MEANINGFUL_MC, 10_000)
        or jumped("liquidity", MEANINGFUL_LIQ, 5_000)
        or jumped("volume", MEANINGFUL_VOL, 5_000)
        or jumped("holders", MEANINGFUL_HOLDERS, 50)
        or jumped("tweet_views", MEANINGFUL_VIEWS, 1_000)
        or jumped("social_mentions", MEANINGFUL_VIEWS, 5)
    )


def discovery_kind(rec, snapshot=None):
    """newly_discovered vs already_trending, using MC at first sight."""
    snap = snapshot or (rec or {}).get("last") or {}
    mc_now = _num(snap.get("mc"), 0) or 0
    mc0 = _num((rec or {}).get("mc_at_discovery"), mc_now) or 0
    if mc0 >= EARLY_MC_AIM and mc_now >= EARLY_MC_AIM:
        return "already_trending"
    if mc0 < EARLY_MC_AIM:
        return "newly_discovered"
    return "already_trending"


def should_alert(state, ca, snapshot=None):
    """Skip duplicates unless the tracked coin made a meaningful update."""
    ensure_state(state)
    alerted = (state.get("alerted") or {}).get(ca)
    rec = (state.get("tracked") or {}).get(ca)
    if not alerted:
        return True, "first alert"
    if meaningful_update(rec, snapshot):
        return True, "meaningful update"
    return False, "duplicate without a meaningful update"


def mark_alerted_track(state, ca, snapshot=None, now=None):
    rec = track_coin(state, ca, snapshot or {}, now=now)
    if rec is not None:
        rec["alerted"] = True
        rec["alert_snapshot"] = dict(rec.get("last") or {})
    return rec


def record_scan_health(state, now=None, report=None, x_failed=False, sources_failed=None):
    """Record gaps vs the 5-minute schedule, API failures, and failed X searches."""
    ensure_state(state)
    now = now if now is not None else _now()
    health = state["scan_health"]
    last = _num(health.get("last_scan_at"))
    warnings = []
    if last is not None:
        gap = now - last
        if gap > GAP_WARN_SEC:
            missed = max(1, int(gap // 300) - 1)
            health["missed_scans"] = int(health.get("missed_scans") or 0) + missed
            health["gaps"] = (health.get("gaps") or [])[-19:] + [{
                "from": last, "to": now, "seconds": round(gap), "missed": missed,
            }]
            warnings.append(f"scan gap {int(gap)}s vs 5-minute schedule ({missed} missed)")
    health["last_scan_at"] = now
    failures = health.setdefault("api_failures", {})
    report = report or {}
    for name, value in report.items():
        if str(name).startswith("_"):
            continue
        text = str(value)
        if text.startswith("fail") or text in ("0",) and name.endswith("fail"):
            if text.startswith("fail"):
                failures[name] = int(failures.get(name) or 0) + 1
                warnings.append(f"{name} failed: {text}")
    for name in sources_failed or []:
        failures[name] = int(failures.get(name) or 0) + 1
        warnings.append(f"{name} failed")
    if x_failed:
        health["x_search_failures"] = int(health.get("x_search_failures") or 0) + 1
        failures["x"] = int(failures.get("x") or 0) + 1
        warnings.append("X search failed")
    health["history"] = (health.get("history") or [])[-47:] + [{
        "ts": now, "warnings": list(warnings),
    }]
    return warnings


def emit_health(warnings, printer=None, actions=False):
    printer = printer or print
    for msg in warnings or []:
        printer("scan_health:", msg)
        if actions:
            printer(f"::warning::{msg}")


def gecko_pool_matches(pool, terms):
    attrs = (pool or {}).get("attributes") if isinstance(pool, dict) else {}
    name = str((attrs or {}).get("name") or "")
    base = name.split("/")[0].strip() if name else ""
    return terms_match_token(base, name, terms)


def run(state, scanner=None, now=None, fetch_json=None, x_search=None, gecko_pools=None):
    """One narrative pass. Network helpers are injected so tests stay offline.

    Returns extra Solana mints found for growing narratives.
    """
    ensure_state(state)
    now = now if now is not None else _now()
    extra = []
    for post in load_watcher_posts():
        ingest_post(state, post, now=now)

    query_count = QUERIES_PER_SCAN
    try:
        import twitterapi_client
        if twitterapi_client.key_configured():
            query_count = twitterapi_client.narrative_query_count(QUERIES_PER_SCAN)
    except Exception:
        query_count = QUERIES_PER_SCAN
    queries = next_queries(state, query_count)
    tweets = []
    if x_search is not None:
        for query in queries:
            try:
                rows = x_search(query) or []
            except Exception:
                rows = []
                record_scan_health(state, now=now, x_failed=True)
            for tweet in rows:
                if isinstance(tweet, dict):
                    tweets.append(tweet)
                    ingest_post(state, {
                        "post_id": tweet.get("id") or tweet.get("post_id"),
                        "author": tweet.get("author") or tweet.get("handle") or "",
                        "text": tweet.get("text") or "",
                        "url": tweet.get("url") or "",
                        "published_at": tweet.get("published_at") or tweet.get("created_timestamp"),
                        "views": tweet.get("views"),
                        "likes": tweet.get("likes"),
                        "reposts": tweet.get("reposts"),
                        "cas": tweet.get("cas") or [],
                    }, now=now)
    elif scanner is not None:
        tweets.extend(_scanner_x_search(scanner, state, queries, now))

    terms = search_terms_for(state)
    fetch = fetch_json
    if fetch is None and scanner is not None:
        fetch = getattr(scanner, "get_json", None)
    if fetch is not None:
        for term in terms:
            if scanner is not None and getattr(scanner, "over_budget", lambda: False)():
                break
            data, _err = fetch(
                "https://api.dexscreener.com/latest/dex/search",
                params={"q": term},
                tries=2,
            )
            pairs = (data or {}).get("pairs") if isinstance(data, dict) else None
            if not isinstance(pairs, list):
                continue
            for pair in pairs:
                if not isinstance(pair, dict):
                    continue
                chain = str(pair.get("chainId") or "").lower()
                if chain not in ("solana", "bsc", "base", "ink"):
                    continue
                ca = ((pair.get("baseToken") or {}).get("address"))
                if not ca:
                    continue
                if str(ca).startswith("0x"):
                    ca = str(ca).lower()
                mc = _num(pair.get("marketCap") or pair.get("fdv"), 0) or 0
                matched = match_pair_to_narratives(pair, state)
                if matched:
                    extra.append(ca)
                    track_coin(state, ca, {
                        "mc": mc,
                        "liq": _num((pair.get("liquidity") or {}).get("usd")),
                        "vol1h": _num((pair.get("volume") or {}).get("h1")),
                        "h1": _num((pair.get("priceChange") or {}).get("h1")),
                        "kind": "narrative",
                        "sym": (pair.get("baseToken") or {}).get("symbol"),
                        "name": (pair.get("baseToken") or {}).get("name"),
                    }, now=now)

    pools = gecko_pools
    if pools is None and scanner is not None and terms:
        pools = _scanner_gecko_new(scanner)
    for pool in pools or []:
        if not gecko_pool_matches(pool, terms):
            continue
        rel = (pool.get("relationships") or {}) if isinstance(pool, dict) else {}
        base = ((rel.get("base_token") or {}).get("data") or {}).get("id") or ""
        mint = base.split("_", 1)[1] if "_" in str(base) else ""
        if mint:
            extra.append(mint.lower() if str(mint).startswith("0x") else mint)

    # Unique, preserve order.
    out, seen = [], set()
    for ca in extra:
        if ca and ca not in seen:
            seen.add(ca)
            out.append(ca)
    state["narrative_mints"] = out[:40]
    return out[:40]


def _twitterapi_narrative_search(scanner, state, queries, now):
    """Paid Latest search for the rotating narrative queries. None means fall back."""
    try:
        import twitterapi_client
    except Exception:
        return None
    printer = getattr(scanner, "log", None) if scanner is not None else None
    if not twitterapi_client.key_configured():
        twitterapi_client.warn(printer, twitterapi_client.paid_skip_reason())
        return None
    tweets = []
    pages = twitterapi_client.pages_per_query()
    for query in queries:
        if scanner is not None and getattr(scanner, "over_budget", lambda: False)():
            break
        rows, err, fallback = twitterapi_client.search_tweets(
            query, pages=pages, printer=printer, now=now,
        )
        if fallback or rows is None:
            twitterapi_client.warn(
                printer,
                f"TwitterAPI.io narrative search unavailable ({twitterapi_client.redact(err)}); falling back to free X/DexScreener paths",
            )
            return None
        for tweet in rows:
            rec_text = tweet.get("text") or ""
            ingest_post(state, {
                "post_id": tweet.get("id"),
                "author": tweet.get("handle") or "",
                "text": rec_text,
                "url": tweet.get("url") or "",
                "published_at": tweet.get("published_at") or tweet.get("created_timestamp"),
                "views": tweet.get("views"),
                "likes": tweet.get("likes"),
                "reposts": tweet.get("reposts"),
                "cas": tweet.get("cas") or [],
            }, now=now)
            tweets.append(tweet)
    return tweets


def _scanner_x_search(scanner, state, queries, now):
    tweets = []
    paid = None
    try:
        paid = _twitterapi_narrative_search(scanner, state, queries, now)
    except Exception:
        paid = None
        try:
            scanner.log("TwitterAPI.io narrative error")
        except Exception:
            pass
    if paid is not None:
        return paid
    try:
        token, err = scanner.x_credentials()
    except Exception:
        token, err = "", "error"
    if not token:
        if err and err != "missing":
            record_scan_health(state, now=now, x_failed=True)
        return tweets
    try:
        start, _end = scanner.x_window()
    except Exception:
        return tweets
    for query in queries:
        params = {
            "query": query,
            "max_results": 20,
            "start_time": scanner._x_stamp(start),
            "tweet.fields": "created_at,entities,public_metrics,author_id,conversation_id",
            "expansions": "author_id",
            "user.fields": "username,public_metrics,verified,verified_type",
        }
        try:
            data, err = scanner.x_get("https://api.x.com/2/tweets/search/recent", token, params)
        except Exception:
            data, err = None, "error"
        if not isinstance(data, dict):
            record_scan_health(state, now=now, x_failed=True)
            try:
                scanner.log("narrative X search failed:", err)
                scanner.actions_warning("narrative X search failed")
            except Exception:
                pass
            continue
        users = scanner._x_user_map(data)
        for tweet in data.get("data") or []:
            if not isinstance(tweet, dict):
                continue
            rec = scanner._tweet_record(tweet, users)
            ingest_post(state, {
                "post_id": tweet.get("id"),
                "author": rec.get("handle") or "",
                "text": tweet.get("text") or "",
                "url": rec.get("url") or "",
                "published_at": None if rec.get("age") is None else now - rec["age"] * 60,
                "views": rec.get("views"),
                "likes": rec.get("likes"),
                "reposts": rec.get("reposts"),
                "cas": rec.get("cas") or [],
            }, now=now)
            tweets.append(tweet)
    return tweets


def _scanner_gecko_new(scanner):
    try:
        data, _err = scanner._gecko_get(
            "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=1"
        )
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    rows = data.get("data") or []
    return rows if isinstance(rows, list) else []

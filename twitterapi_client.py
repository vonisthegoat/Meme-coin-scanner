"""TwitterAPI.io client. Primary X/Twitter source when TWITTERAPI_IO_KEY is set.

Paid calls stay bounded: one Latest page per rotating query, key accounts on a
cadence, and env-var overrides. The API key is never logged. HTTP 401/402/403/429,
credit exhaustion, and network errors mark this run unavailable so callers can
fall back to the existing free X / fxtwitter / RSS / DexScreener paths.
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

BASE = "https://api.twitterapi.io"
SEARCH_URL = BASE + "/twitter/tweet/advanced_search"
LAST_TWEETS_URL = BASE + "/twitter/user/last_tweets"
HTTP_TIMEOUT = 15
FALLBACK_STATUSES = frozenset({401, 402, 403, 429})
CREDIT_MARKS = (
    "credit", "credits is not enough", "not enough", "quota", "balance",
    "recharge", "out of credit", "payment required",
)
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)",
    "Accept": "application/json",
})

_UNAVAILABLE = ""
_WARNED = set()

# Repo-level pause. A running GitHub Actions loop keeps TWITTERAPI_IO_KEY in
# its process env after checkout, so the next git pull of this file must stop
# paid calls even when the workflow already loaded the secret.
PAID_SCANNER_PAUSED = False


def api_key():
    if PAID_SCANNER_PAUSED and os.environ.get("TWITTERAPI_ENABLED", "").strip().lower() != "true":
        return ""
    return os.environ.get("TWITTERAPI_IO_KEY", "").strip()


def key_configured():
    return bool(api_key())


def reset_run():
    """Clear the per-process circuit breaker. Tests call this between cases."""
    global _UNAVAILABLE
    _UNAVAILABLE = ""
    _WARNED.clear()


def unavailable_reason():
    return _UNAVAILABLE


def mark_unavailable(reason):
    global _UNAVAILABLE
    _UNAVAILABLE = str(reason or "unavailable")


def _env_int(name, default, lo=1, hi=20):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def pages_per_query():
    return _env_int("TWITTERAPI_PAGES", 1, lo=1, hi=3)


def lookback_minutes():
    return _env_int("TWITTERAPI_LOOKBACK_MIN", 40, lo=5, hi=24 * 60)


def account_every():
    return _env_int("TWITTERAPI_ACCOUNT_EVERY", 3, lo=1, hi=48)


def narrative_query_count(default=2):
    return _env_int("TWITTERAPI_NARRATIVE_QUERIES", default, lo=1, hi=6)


def watcher_interval_sec():
    return _env_int("TWITTERAPI_WATCHER_SEC", 300, lo=60, hi=3600)


def key_accounts():
    raw = os.environ.get("TWITTERAPI_ACCOUNTS", "elonmusk").strip()
    names = []
    for part in raw.split(","):
        handle = part.strip().lstrip("@")
        if handle and handle not in names:
            names.append(handle)
    return names[:8]


def redact(text):
    """Strip the API key and obvious header values from log text."""
    blob = str(text or "")
    # Always strip the raw env key. The pause switch hides it from callers, but
    # a running job can still have TWITTERAPI_IO_KEY loaded in the environment.
    key = os.environ.get("TWITTERAPI_IO_KEY", "").strip()
    if key:
        blob = blob.replace(key, "***")
    blob = re.sub(r"(?i)(x-api-key\s*[:=]\s*)\S+", r"\1***", blob)
    return blob


def warn(printer, message):
    text = redact(message)
    tag = text[:80]
    if tag in _WARNED:
        return
    _WARNED.add(tag)
    if printer:
        printer(text)
    else:
        print(text, flush=True)


def _credit_exhausted(status, body_text):
    blob = (body_text or "").lower()
    if status == 402:
        return True
    return any(mark in blob for mark in CREDIT_MARKS)


def _should_fallback(status, body_text, network=False):
    if network:
        return True
    if status in FALLBACK_STATUSES:
        return True
    if _credit_exhausted(status, body_text):
        return True
    return False


def _body_text(response):
    try:
        return response.text or ""
    except Exception:
        return ""


def _get(url, params, getter=None):
    """GET one TwitterAPI.io page. Returns (payload, error, fallback)."""
    if _UNAVAILABLE:
        return None, _UNAVAILABLE, True
    key = api_key()
    if not key:
        return None, "missing key", True
    headers = {"X-API-Key": key}
    fetch = getter or SESSION.get
    last_err = "no response"
    for attempt in range(2):
        try:
            response = fetch(url, params=params, headers=headers, timeout=HTTP_TIMEOUT)
        except requests.RequestException as exc:
            last_err = type(exc).__name__
            if attempt == 0:
                time.sleep(1)
                continue
            mark_unavailable("network error")
            return None, last_err, True
        except Exception as exc:
            mark_unavailable("network error")
            return None, type(exc).__name__, True
        status = getattr(response, "status_code", 0) or 0
        body = _body_text(response)
        if _should_fallback(status, body):
            reason = f"HTTP {status}" if status else "request failed"
            if _credit_exhausted(status, body):
                reason = f"HTTP {status} out of credits" if status else "out of credits"
            mark_unavailable(reason)
            return None, reason, True
        if status in (500, 502, 503) or status >= 500:
            last_err = f"HTTP {status}"
            if attempt == 0:
                time.sleep(1)
                continue
            mark_unavailable(last_err)
            return None, last_err, True
        if status != 200:
            last_err = f"HTTP {status}"
            return None, last_err, status in FALLBACK_STATUSES
        try:
            payload = response.json()
        except ValueError:
            mark_unavailable("bad json")
            return None, "bad json", True
        if not isinstance(payload, dict):
            return None, "bad payload", True
        if str(payload.get("status") or "").lower() == "error":
            msg = str(payload.get("msg") or payload.get("message") or "error")
            if _credit_exhausted(200, msg) or _should_fallback(200, msg):
                mark_unavailable("out of credits" if _credit_exhausted(200, msg) else "api error")
                return None, redact(msg)[:120], True
            return None, redact(msg)[:120], False
        return payload, None, False
    mark_unavailable(last_err)
    return None, last_err, True


def _num(value):
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_created(raw):
    """Unix seconds from TwitterAPI createdAt, ISO, or a numeric timestamp."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
        return value / 1000.0 if value > 10_000_000_000 else value
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        pass
    iso = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _iso(ts):
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return ""
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _author_obj(raw):
    author = raw.get("author") if isinstance(raw, dict) else None
    if not isinstance(author, dict):
        author = {}
    handle = (
        author.get("userName")
        or author.get("username")
        or author.get("screen_name")
        or raw.get("userName")
        or ""
    )
    followers = _num(author.get("followers"))
    if followers is None:
        followers = _num(author.get("followers_count"))
    verified = bool(
        author.get("isBlueVerified")
        or author.get("isVerified")
        or author.get("verified") is True
    )
    verified_type = author.get("verifiedType") or author.get("verified_type") or ""
    if verified and not verified_type:
        verified_type = "blue" if author.get("isBlueVerified") else "verified"
    out = {
        "id": str(author.get("id") or raw.get("author_id") or ""),
        "username": str(handle or ""),
        "screen_name": str(handle or ""),
        "name": str(author.get("name") or ""),
        "followers": followers,
        "followers_count": followers,
        "verified": verified,
        "verified_type": verified_type,
        "isBlueVerified": bool(author.get("isBlueVerified")),
    }
    if followers is not None:
        out["public_metrics"] = {"followers_count": followers}
    return out


def _nested_tweet(raw, *keys):
    if not isinstance(raw, dict):
        return None
    for key in keys:
        item = raw.get(key)
        if isinstance(item, dict) and (item.get("id") or item.get("text")):
            return item
    return None


def tweet_url(raw, handle="", tweet_id=""):
    url = ""
    if isinstance(raw, dict):
        url = str(raw.get("url") or raw.get("twitterUrl") or "")
        tweet_id = tweet_id or str(raw.get("id") or "")
        if not handle:
            handle = _author_obj(raw).get("username") or ""
    if isinstance(url, str) and url.startswith("https://"):
        return url.replace("https://twitter.com/", "https://x.com/")
    if tweet_id and str(tweet_id).isdigit():
        who = handle or "i/web"
        return f"https://x.com/{who}/status/{tweet_id}"
    return ""


def normalize_tweet(raw):
    """Scanner- and narrative-friendly tweet. Quoted/reposted text is kept for CA search."""
    if not isinstance(raw, dict) or not raw.get("id"):
        return None
    author = _author_obj(raw)
    created_ts = parse_created(raw.get("createdAt") or raw.get("created_at") or raw.get("created_timestamp"))
    views = _num(raw.get("viewCount") if "viewCount" in raw else raw.get("views"))
    if views is None:
        views = _num(raw.get("impression_count"))
    likes = _num(raw.get("likeCount") if "likeCount" in raw else raw.get("likes"))
    if likes is None:
        likes = _num(raw.get("like_count"))
    reposts = _num(raw.get("retweetCount") if "retweetCount" in raw else raw.get("retweets"))
    if reposts is None:
        reposts = _num(raw.get("retweet_count"))
    quoted = _nested_tweet(raw, "quoted_tweet", "quotedTweet", "quote")
    retweeted = _nested_tweet(raw, "retweeted_tweet", "retweetedTweet", "retweet")
    own = str(raw.get("text") or "")
    extra_parts = []
    quoted_norm = normalize_tweet(quoted) if quoted else None
    retweeted_norm = normalize_tweet(retweeted) if retweeted else None
    if quoted_norm and quoted_norm.get("text"):
        extra_parts.append(quoted_norm["text"])
    if retweeted_norm and retweeted_norm.get("text") and retweeted_norm.get("text") != own:
        extra_parts.append(retweeted_norm["text"])
    text = own
    if extra_parts:
        text = "\n".join(part for part in (own, *extra_parts) if part)
    entities = raw.get("entities") if isinstance(raw.get("entities"), dict) else {}
    tweet_id = str(raw.get("id"))
    handle = author.get("username") or ""
    url = tweet_url(raw, handle, tweet_id)
    metrics = {}
    if views is not None:
        metrics["impression_count"] = views
    if likes is not None:
        metrics["like_count"] = likes
    if reposts is not None:
        metrics["retweet_count"] = reposts
    return {
        "id": tweet_id,
        "text": text,
        "own_text": own,
        "url": url,
        "created_at": _iso(created_ts) if created_ts is not None else (raw.get("createdAt") or raw.get("created_at") or ""),
        "created_timestamp": created_ts,
        "createdAt": raw.get("createdAt") or "",
        "author_id": author.get("id") or "",
        "author": author,
        "handle": handle,
        "views": views,
        "likes": likes,
        "reposts": reposts,
        "viewCount": views,
        "likeCount": likes,
        "retweetCount": reposts,
        "public_metrics": metrics,
        "entities": entities,
        "quoted_tweet": quoted_norm,
        "retweeted_tweet": retweeted_norm,
        "is_quote": bool(raw.get("isQuote") or quoted_norm),
        "is_retweet": bool(raw.get("isRetweet") or retweeted_norm),
        "published_at": created_ts,
        "lang": raw.get("lang") or "",
    }


def tweets_from_payload(payload):
    """Pull tweet objects out of advanced_search or last_tweets bodies."""
    if not isinstance(payload, dict):
        return []
    rows = payload.get("tweets")
    if not isinstance(rows, list):
        data = payload.get("data")
        if isinstance(data, dict):
            rows = data.get("tweets")
        elif isinstance(data, list):
            rows = data
    if not isinstance(rows, list):
        return []
    out = []
    seen = set()
    for row in rows:
        tweet = normalize_tweet(row)
        if not tweet or tweet["id"] in seen:
            continue
        seen.add(tweet["id"])
        out.append(tweet)
    return out


def users_from_tweets(tweets):
    users = {}
    for tweet in tweets or []:
        author = tweet.get("author") if isinstance(tweet, dict) else None
        if not isinstance(author, dict):
            continue
        uid = str(author.get("id") or tweet.get("author_id") or "")
        if uid:
            users[uid] = author
        handle = author.get("username") or ""
        if handle:
            users[handle] = author
    return users


def with_lookback(query, now=None, minutes=None):
    text = str(query or "").strip()
    if not text or "since_time:" in text:
        return text
    now = time.time() if now is None else now
    window = lookback_minutes() if minutes is None else minutes
    since = int(now - window * 60)
    stamped = f"{text} since_time:{since}"
    return stamped if len(stamped) <= 512 else text


def advanced_search(query, query_type="Latest", cursor="", getter=None, printer=None):
    """One advanced_search page. queryType defaults to Latest."""
    if not key_configured():
        warn(printer, "TwitterAPI.io skipped: TWITTERAPI_IO_KEY is unset; falling back to free X/DexScreener paths")
        return None, "missing key", True
    params = {"query": str(query or ""), "queryType": query_type or "Latest"}
    if cursor:
        params["cursor"] = cursor
    payload, err, fallback = _get(SEARCH_URL, params, getter=getter)
    if fallback:
        warn(printer, f"TwitterAPI.io search unavailable ({err}); falling back to free X/DexScreener paths")
    return payload, err, fallback


def last_tweets(user_name, cursor="", getter=None, printer=None):
    """One last_tweets page for a screen name."""
    if not key_configured():
        warn(printer, "TwitterAPI.io skipped: TWITTERAPI_IO_KEY is unset; falling back to free X/DexScreener paths")
        return None, "missing key", True
    handle = str(user_name or "").strip().lstrip("@")
    if not handle:
        return None, "missing userName", False
    params = {"userName": handle}
    if cursor:
        params["cursor"] = cursor
    payload, err, fallback = _get(LAST_TWEETS_URL, params, getter=getter)
    if fallback:
        warn(printer, f"TwitterAPI.io last_tweets unavailable ({err}); falling back to free X/DexScreener paths")
    return payload, err, fallback


def search_tweets(query, pages=None, getter=None, printer=None, now=None, lookback=True):
    """Bounded Latest search. Returns (tweets, error, fallback). tweets is None on fallback."""
    if not key_configured():
        warn(printer, "TwitterAPI.io skipped: TWITTERAPI_IO_KEY is unset; falling back to free X/DexScreener paths")
        return None, "missing key", True
    if _UNAVAILABLE:
        warn(printer, f"TwitterAPI.io unavailable ({_UNAVAILABLE}); falling back to free X/DexScreener paths")
        return None, _UNAVAILABLE, True
    q = with_lookback(query, now=now) if lookback else str(query or "")
    limit = pages_per_query() if pages is None else max(1, min(3, int(pages)))
    collected = []
    cursor = ""
    seen_cursors = set()
    for _ in range(limit):
        payload, err, fallback = advanced_search(q, "Latest", cursor=cursor, getter=getter, printer=printer)
        if fallback or payload is None:
            if collected:
                return collected, err, False
            return None, err, True if fallback or payload is None else False
        collected.extend(tweets_from_payload(payload))
        if not payload.get("has_next_page"):
            break
        nxt = str(payload.get("next_cursor") or "")
        if not nxt or nxt in seen_cursors:
            break
        seen_cursors.add(nxt)
        cursor = nxt
    # Unique, preserve order.
    out, seen = [], set()
    for tweet in collected:
        if tweet["id"] in seen:
            continue
        seen.add(tweet["id"])
        out.append(tweet)
    return out, None, False


def account_tweets(user_name, getter=None, printer=None):
    """One last_tweets page. Returns (tweets, error, fallback)."""
    if not key_configured():
        return None, "missing key", True
    if _UNAVAILABLE:
        return None, _UNAVAILABLE, True
    payload, err, fallback = last_tweets(user_name, getter=getter, printer=printer)
    if fallback or payload is None:
        return None, err, True if fallback or payload is None else False
    return tweets_from_payload(payload), None, False


def due_for_accounts(state, every=None):
    """True when this scan should spend credits on key-account timelines."""
    if not isinstance(state, dict):
        return True
    gap = account_every() if every is None else max(1, int(every))
    try:
        tick = int(state.get("twitterapi_account_tick") or 0)
    except (TypeError, ValueError):
        tick = 0
    state["twitterapi_account_tick"] = tick + 1
    return tick % gap == 0


def fetch_key_accounts(state=None, getter=None, printer=None):
    """last_tweets for configured accounts when the cadence says this scan is due."""
    if not key_configured() or _UNAVAILABLE:
        return [], None, False
    if not due_for_accounts(state):
        return [], None, False
    tweets = []
    for handle in key_accounts():
        rows, err, fallback = account_tweets(handle, getter=getter, printer=printer)
        if fallback:
            return tweets, err, True
        tweets.extend(rows or [])
    return tweets, None, False


def narrative_posts(tweets):
    """Rows narratives.run can ingest from an injected x_search."""
    posts = []
    for tweet in tweets or []:
        if not isinstance(tweet, dict):
            continue
        posts.append({
            "id": tweet.get("id"),
            "post_id": tweet.get("id"),
            "text": tweet.get("text") or "",
            "author": tweet.get("handle") or (tweet.get("author") or {}).get("username") or "",
            "handle": tweet.get("handle") or "",
            "url": tweet.get("url") or "",
            "published_at": tweet.get("published_at") or tweet.get("created_timestamp"),
            "created_timestamp": tweet.get("created_timestamp"),
            "views": tweet.get("views"),
            "likes": tweet.get("likes"),
            "reposts": tweet.get("reposts"),
            "cas": tweet.get("cas") or [],
        })
    return posts

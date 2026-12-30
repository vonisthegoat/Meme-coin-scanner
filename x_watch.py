"""Free X watch. Poll tracked accounts through fxtwitter timelines.

No login and no paid key. Official X search stays off. A found tweet marks
the coin as tweeted. Safety, lane checks, the momentum gate, and bragged_cas
still apply.
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

import brag_block
import decisionlog
import sol_early_trending as early
import source_scorecard

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "sources", "x_watch_accounts.json")
HTTP_TIMEOUT = 5
ACCOUNT_CAP = 60
WORKERS = 4
SAFETY_CAP = 4
LOOKBACK_SEC = 6 * 3600
KEEP_SEEN = 800
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"})

# 0 is not in the Solana alphabet, so a bare base58 lookbehind can grab a slice of a 0x EVM address.
_CA = re.compile(r"(?<![0-9A-Za-z])([1-9A-HJ-NP-Za-km-z]{32,44})(?![0-9A-Za-z])")
_LINK = re.compile(
    r"(?:https?://)?(?:www\.)?(?:pump\.fun/(?:coin/)?|dexscreener\.com/solana/|"
    r"birdeye\.so/token/|gmgn\.ai/sol/token/|photon-sol\.tinyastro\.io/(?:en/)?(?:lp|token)/|"
    r"axiom\.trade/(?:meme|t)/)([1-9A-HJ-NP-Za-km-z]{32,44})",
    re.I,
)
_TICKER = re.compile(r"\$([A-Za-z][A-Za-z0-9]{0,19})")


def load_accounts():
    try:
        with open(CONFIG) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    rows = data.get("accounts") if isinstance(data, dict) else data
    out = []
    seen = set()
    for row in rows or []:
        handle = str(row.get("handle") if isinstance(row, dict) else row or "").lstrip("@").strip()
        if not handle or handle.lower() in seen:
            continue
        seen.add(handle.lower())
        out.append(handle)
    return out


def source_name(handle):
    return "x_watch:" + str(handle or "").lstrip("@")


def _blob(row):
    parts = [
        str((row or {}).get("text") or ""),
        str((row or {}).get("raw_text") or ""),
        str((row or {}).get("url") or ""),
    ]
    quote = (row or {}).get("quote")
    if isinstance(quote, dict):
        parts.append(str(quote.get("text") or ""))
        parts.append(str(quote.get("raw_text") or ""))
        parts.append(str(quote.get("url") or ""))
    card = (row or {}).get("embed_card")
    if isinstance(card, dict):
        parts.append(str(card.get("url") or ""))
    return "\n".join(parts)


def extract_mentions(row):
    """CA and link first. Tickers only when the tweet has no contract."""
    blob = _blob(row)
    cas = []
    for ca in _LINK.findall(blob) + _CA.findall(blob):
        if ca not in cas:
            cas.append(ca)
    tickers = []
    if not cas:
        for ticker in _TICKER.findall((row or {}).get("text") or ""):
            up = ticker.upper()
            if up not in tickers:
                tickers.append(up)
    mentions = []
    if cas:
        for ca in cas[:3]:
            mentions.append({"cas": [ca], "ticker": "", "name": "", "post_has_ca": True})
    else:
        for ticker in tickers[:3]:
            mentions.append({"cas": [], "ticker": ticker, "name": "", "post_has_ca": False})
    return mentions


def fetch_timeline(scanner, handle):
    """Default statuses first, then with_replies. Returns (rows, error).

    fxtwitter timelines often 404 or 500 between quarter hours. One short try
    per URL is enough; the next scan rotates back to the account.
    """
    urls = [
        f"https://api.fxtwitter.com/2/profile/{handle}/statuses?count=20",
        f"https://api.fxtwitter.com/2/profile/{handle}/statuses?count=20&with_replies=1",
    ]
    last_err = "empty"
    for url in urls:
        try:
            response = SESSION.get(url, timeout=HTTP_TIMEOUT)
        except requests.RequestException as exc:
            last_err = type(exc).__name__
            continue
        if response.status_code != 200:
            last_err = f"HTTP {response.status_code}"
            continue
        try:
            data = response.json()
        except ValueError:
            last_err = "bad json"
            continue
        rows = data.get("results") if isinstance(data, dict) else None
        if isinstance(rows, list) and rows:
            return rows, None
        last_err = f"code {data.get('code')}" if isinstance(data, dict) else "empty"
    return [], last_err


def _rotate(accounts, state, cap):
    book = state.setdefault("x_watch", {})
    if not isinstance(book, dict):
        state["x_watch"] = book = {}
    start = int(book.get("cursor") or 0) % max(len(accounts), 1)
    ordered = accounts[start:] + accounts[:start]
    batch = ordered[:cap]
    book["cursor"] = (start + len(batch)) % max(len(accounts), 1)
    return batch


def _seen(state):
    book = state.setdefault("x_watch", {})
    seen = book.setdefault("seen", [])
    if not isinstance(seen, list):
        book["seen"] = seen = []
    return seen


def run(state, scanner, token, chat_id, dry_run, deadline=None):
    log = getattr(scanner, "log", print)
    accounts = load_accounts()
    stats = {"accounts": 0, "tweets": 0, "matched": 0, "passed": 0, "posted": 0, "failed": 0, "skipped": 0}
    if not accounts:
        log("x_watch skipped: no accounts configured")
        return stats
    batch = _rotate(accounts, state, ACCOUNT_CAP)
    seen = _seen(state)
    seen_set = set(seen)
    safety_used = 0
    now = time.time()
    fetched = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fetch_timeline, scanner, handle): handle for handle in batch}
        for future in as_completed(futures):
            handle = futures[future]
            try:
                fetched[handle] = future.result()
            except Exception as exc:
                fetched[handle] = ([], type(exc).__name__)

    def lookup_ca(ca):
        data, _err = scanner.get_json(f"https://api.dexscreener.com/tokens/v1/solana/{ca}")
        if isinstance(data, list):
            return early._best_pair(data)
        return None

    def search(query):
        data, _err = scanner.get_json(
            "https://api.dexscreener.com/latest/dex/search",
            params={"q": query},
            tries=1,
        )
        if isinstance(data, dict):
            return data.get("pairs") or []
        return []

    for handle in batch:
        if deadline is not None and time.time() >= deadline:
            break
        if getattr(scanner, "over_budget", lambda: False)():
            break
        stats["accounts"] += 1
        source = source_name(handle)
        if source not in source_scorecard.SOURCES:
            source_scorecard.SOURCES = tuple(list(source_scorecard.SOURCES) + [source])
        rows, err = fetched.get(handle) or ([], "missing")
        if not rows:
            stats["skipped"] += 1
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            tweet_id = str(row.get("id") or "")
            if not tweet_id or tweet_id in seen_set:
                continue
            ts = row.get("created_timestamp")
            if isinstance(ts, (int, float)) and now - ts > LOOKBACK_SEC:
                continue
            stats["tweets"] += 1
            seen.append(tweet_id)
            seen_set.add(tweet_id)
            mentions = extract_mentions(row)
            if not mentions:
                continue
            author = row.get("author") if isinstance(row.get("author"), dict) else {}
            tweet_url = row.get("url") or f"https://x.com/{handle}/status/{tweet_id}"
            for mention in mentions:
                pair, why = early.resolve_mention(mention, ts, lookup_ca, search)
                ticker = mention.get("ticker") or ""
                if not pair:
                    stats["skipped"] += 1
                    decisionlog.record(source, "", ticker, "skip", why)
                    source_scorecard.record_mention(state, {
                        "source": source, "post_id": tweet_id, "post_ts": ts,
                        "ticker": ticker, "ca": None, "skip_reason": why, "posted": False,
                    })
                    continue
                stats["matched"] += 1
                ca = scanner.normalize_ca((pair.get("baseToken") or {}).get("address"))
                source_scorecard.record_mention(state, {
                    "source": source, "post_id": tweet_id, "post_ts": ts,
                    "name": (pair.get("baseToken") or {}).get("name") or "",
                    "ticker": (pair.get("baseToken") or {}).get("symbol") or ticker,
                    "ca": ca, "mc_at_post": early._pair_mc(pair), "posted": False,
                })
                if ca in (state.get("alerted") or {}):
                    stats["skipped"] += 1
                    decisionlog.record(source, ca, ticker, "skip", "already called")
                    continue
                if brag_block.blocked(state, ca):
                    stats["skipped"] += 1
                    decisionlog.record(source, ca, ticker, "skip", "bragged_cas")
                    continue
                if source_scorecard.is_distrusted(state, source) or source_scorecard.is_distrusted(state, "x_watch"):
                    stats["skipped"] += 1
                    continue
                limits = dict(scanner.TWEET_LIMITS)
                ok, pre_why, metrics = scanner.prefilter(ca, pair, limits)
                metrics["source"] = source
                metrics["lane"] = "tweet"
                metrics["lane_tag"] = f"Source: x_watch @{handle}"
                metrics["tweet_url"] = tweet_url
                metrics["tweet_handle"] = handle
                metrics["tweet_text"] = row.get("text") or ""
                metrics["tweet_views"] = row.get("views")
                metrics["tweet_likes"] = row.get("likes")
                metrics["tweet_followers"] = author.get("followers")
                metrics["tweet_time"] = ts
                metrics["x_watch"] = True
                if not ok:
                    import runstart
                    rok, _rwhy = runstart.check(metrics, pair, state)
                    if rok:
                        import big_runner
                        ok, pre_why, metrics2 = scanner.prefilter(ca, pair, big_runner.limits(metrics.get("mc")))
                        if ok:
                            metrics = metrics2
                            metrics["source"] = source
                            metrics["lane"] = "tweet"
                            metrics["lane_tag"] = f"Source: x_watch @{handle}"
                            metrics["tweet_url"] = tweet_url
                            metrics["tweet_handle"] = handle
                            metrics["tweet_text"] = row.get("text") or ""
                            metrics["tweet_views"] = row.get("views")
                            metrics["tweet_followers"] = author.get("followers")
                            metrics["tweet_time"] = ts
                            metrics["x_watch"] = True
                    if not ok:
                        stats["failed"] += 1
                        decisionlog.record(source, ca, metrics.get("sym"), "fail", pre_why)
                        continue
                if safety_used >= SAFETY_CAP:
                    stats["skipped"] += 1
                    continue
                safety_used += 1
                verdict, safe_why, info = scanner.safety_analyze(metrics)
                if verdict != "pass":
                    stats["failed"] += 1
                    decisionlog.record(source, ca, metrics.get("sym"), "fail", safe_why)
                    continue
                stats["passed"] += 1
                decisionlog.record(source, ca, metrics.get("sym"), "pass", "ok")
                if scanner.deliver_alert(state, token, chat_id, metrics, info):
                    stats["posted"] += 1
                    for item in (state.get("source_scorecard") or {}).get("mentions") or []:
                        if isinstance(item, dict) and item.get("ca") == ca and item.get("post_id") == tweet_id:
                            item["posted"] = True
    if len(seen) > KEEP_SEEN:
        state["x_watch"]["seen"] = seen[-KEEP_SEEN:]
    log(
        f"x_watch: accounts {stats['accounts']}, tweets {stats['tweets']}, "
        f"matched {stats['matched']}, passed {stats['passed']}, posted {stats['posted']}"
    )
    return stats

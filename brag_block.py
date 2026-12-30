"""Permanent no-post block after any watched Telegram gain post.

A coin that a watched group already said is up, by any amount, has already
run. Scorecard and claim tracking still follow it. Free public t.me pages only.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone

import sol_early_trending as early

# Any posted gain, however small. Bare percents such as bundle 90% do not count.
_GAIN = re.compile(
    r"(?:"
    r"\bis\s+up\b"
    r"|\bdid\s+\d+(?:\.\d+)?\s*[xX]\b"
    r"|\bup\s+\d+(?:\.\d+)?\s*(?:[xX]|%)"
    r"|\b\d+(?:\.\d+)?\s*%\s*up\b"
    r"|\+\s*\d+(?:\.\d+)?\s*%"
    r"|\b\d+(?:\.\d+)?\s*[xX]\b"
    r"|\bcalled\s+at\b"
    r"|\bfrom\s+entry\b"
    r")",
    re.I,
)


def is_gain_text(text):
    """True for any gain/brag wording, including emoji-wrapped variants."""
    blob = early._clean(text or "")
    blob = blob.replace("\u200e", "").replace("\u200f", "").replace("\u2060", "")
    return bool(_GAIN.search(blob))


def ensure(state):
    book = state.setdefault("bragged_cas", {})
    if not isinstance(book, dict):
        state["bragged_cas"] = book = {}
    return book


def blocked(state, ca):
    if not ca or not isinstance(state, dict):
        return False
    book = state.get("bragged_cas")
    if not isinstance(book, dict):
        return False
    if ca in book:
        return True
    low = str(ca).lower()
    return any(str(key).lower() == low for key in book)


def add(state, ca, channel, ts=None, post_id=None):
    """Record a CA once. The first brag wins and the row is never removed."""
    if not isinstance(state, dict) or not ca:
        return False
    book = ensure(state)
    key = str(ca)
    if key in book or blocked(state, key):
        return False
    when = ts if isinstance(ts, (int, float)) and not isinstance(ts, bool) else time.time()
    book[key] = {
        "ts": when,
        "channel": str(channel or ""),
        "post_id": post_id,
        "seen_at": time.time(),
    }
    return True


def _cas_from_mention(mention):
    found = []
    for ca in (mention or {}).get("cas") or []:
        if ca and ca not in found:
            found.append(ca)
    return found


def harvest_post(state, post, channel):
    """Add every CA-first mint on a gain or recap-gain post. Returns how many were new."""
    text = (post or {}).get("text") or ""
    html = (post or {}).get("html") or ""
    gain_post = is_gain_text(text)
    recap = "top early trending" in text.lower() or "recap" in text.lower()
    if not gain_post and not recap:
        return 0
    added = 0
    mentions = early.extract_mentions(post) if post else []
    # Recap lines carry the multiple on the same line as the CA.
    if recap and html:
        for chunk in re.split(r"<br\s*/?>", html, flags=re.I):
            line = early._strip_html(chunk)
            if not is_gain_text(line) and not gain_post:
                continue
            for href in early._HREF.findall(chunk):
                for ca in early._cas_from_href(href):
                    if add(state, ca, channel, (post or {}).get("ts"), (post or {}).get("id")):
                        added += 1
    for mention in mentions:
        line_gain = gain_post or recap or is_gain_text(mention.get("ticker") or "")
        if not line_gain:
            continue
        for ca in _cas_from_mention(mention):
            if add(state, ca, channel, (post or {}).get("ts"), (post or {}).get("id")):
                added += 1
    # Whole-post CA links if mention parsing found none.
    if gain_post:
        for href in (post or {}).get("hrefs") or []:
            for ca in early._cas_from_href(href):
                if add(state, ca, channel, (post or {}).get("ts"), (post or {}).get("id")):
                    added += 1
        for ca in early._cas_from_blob(text):
            if add(state, ca, channel, (post or {}).get("ts"), (post or {}).get("id")):
                added += 1
    return added


def _today_utc(ts, now=None):
    now = time.time() if now is None else now
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return False
    day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    today = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    return day == today


def backfill_mentions(state, now=None):
    """Use today's already-parsed mentions that recorded a gain or a brag/recap."""
    added = 0
    mentions = ((state or {}).get("source_scorecard") or {}).get("mentions") or []
    for row in mentions:
        if not isinstance(row, dict) or not row.get("ca"):
            continue
        if not _today_utc(row.get("post_ts"), now=now):
            continue
        kind = str(row.get("post_type") or "")
        claimed = row.get("claimed_mult") or row.get("claimed_raw")
        if kind not in ("brag", "recap") and not claimed:
            continue
        if add(state, row.get("ca"), row.get("source"), row.get("post_ts"), row.get("post_id")):
            added += 1
    return added


def _fetch(scanner, url):
    try:
        if scanner is not None and getattr(scanner, "SESSION", None) is not None:
            scanner.STATS["http_calls"] = scanner.STATS.get("http_calls", 0) + 1
            resp = scanner.SESSION.get(url, timeout=8, headers=getattr(scanner, "UA", None) or {})
            if resp.status_code != 200:
                return None
            return resp.text
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.read().decode("utf-8", "replace")
    except Exception:
        return None


def harvest_watched(state, scanner=None, log=None):
    """Read every watched preview and block gain CAs before any posting decision."""
    log = log or (getattr(scanner, "log", None) if scanner is not None else print)
    ensure(state)
    added = backfill_mentions(state)
    channels = [("solearlytrending", "https://t.me/s/solearlytrending", "sol_early_trending")]
    try:
        import tg_channels
        for row in tg_channels.load_channels():
            cid = row.get("id")
            if cid:
                channels.append((cid, row.get("url") or f"https://t.me/s/{cid}", "tg_" + cid))
    except Exception:
        pass
    for cid, url, source in channels:
        page = _fetch(scanner, url)
        if not page:
            if log:
                log(f"brag harvest skipped: {source}")
            continue
        try:
            posts = early.parse_preview(page, channel=cid)
        except Exception:
            continue
        for post in posts:
            added += harvest_post(state, post, source)
    if log:
        log(f"brag blocklist: {len(ensure(state))} CAs, {added} new this pass")
    return added


def merge_books(base, incoming):
    """Union two blocklists. The earlier brag row is kept."""
    out = {}
    for book in (base, incoming):
        if not isinstance(book, dict):
            continue
        for ca, row in book.items():
            if not ca:
                continue
            prev = out.get(ca)
            if not isinstance(prev, dict):
                out[ca] = row if isinstance(row, dict) else {"ts": time.time(), "channel": ""}
                continue
            if isinstance(row, dict):
                prev_ts = prev.get("ts") if isinstance(prev.get("ts"), (int, float)) else None
                row_ts = row.get("ts") if isinstance(row.get("ts"), (int, float)) else None
                if prev_ts is None or (row_ts is not None and row_ts < prev_ts):
                    out[ca] = row
    return out

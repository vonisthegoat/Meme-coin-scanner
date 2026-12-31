"""Free SOL Early Trending source. Public t.me preview only. No Telegram API."""
from __future__ import annotations

import html as htmlmod
import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlparse

import json
import os

import decisionlog
import source_scorecard

PREVIEW_URL = "https://t.me/s/solearlytrending"
FAST_STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sol_early_state.json")
SOURCE = "sol_early_trending"
LANE_TAG = "Source: SOL Early Trending"
HTTP_TIMEOUT = 8
SEARCH_CAP = 12
SAFETY_CAP = 6
POST_CAP = 1
RECENT_PAIR_HOURS = 48
POST_SLACK_SEC = 15 * 60
VOLUME_LEAD = 1.5
SOL_EARLY_MC_MAX = 60_000
SOL_EARLY_AGE_MAX_MINUTES = 60.0
SOL_EARLY_MAX_POST_MOVE_MULT = 2.0
SOL_EARLY_REQUIRE_SOCIAL = False
RETRY_KEEP_SEC = 60 * 60

_POST_ID = re.compile(r'data-post="solearlytrending/(\d+)"')
_TIME = re.compile(r'<time[^>]*datetime="([^"]+)"')
_TEXT = re.compile(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
_HREF = re.compile(r'href="([^"]+)"')
_TAG = re.compile(r"<[^>]+>")
_CA = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])([1-9A-HJ-NP-Za-km-z]{32,44})(?![1-9A-HJ-NP-Za-km-z])")
_PARTIAL = re.compile(r"\b([1-9A-HJ-NP-Za-km-z]{6,31})\b")
_TICKER = re.compile(r"\$([A-Za-z0-9]{1,20})")
_CLAIM_X = re.compile(r"(?:up\s+)?(\d+(?:\.\d+)?)\s*[xX]\b")
_CLAIM_PCT = re.compile(r"(?:up\s+(\d+(?:\.\d+)?)\s*%|(\d+(?:\.\d+)?)\s*%\s*up|\+(\d+(?:\.\d+)?)\s*%)")
_SKIP_POST = re.compile(r"24hr Early Trending Stats|Join Premium|pinned", re.I)


def _clean(text):
    text = htmlmod.unescape(text or "")
    text = text.replace("\u200e", "").replace("\u200f", "").replace("\u2060", "")
    return text


def _strip_html(blob):
    blob = re.sub(r"<br\s*/?>", "\n", blob or "", flags=re.I)
    return _clean(_TAG.sub("", blob))


def _post_ts(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def parse_preview(page, channel="solearlytrending"):
    """Return posts oldest-to-newest: id, ts, text, hrefs."""
    page = page or ""
    ids = [int(item) for item in re.findall(r'data-post="%s/(\d+)"' % re.escape(channel), page, re.I)]
    times = _TIME.findall(page)
    texts = _TEXT.findall(page)
    posts = []
    for i, post_id in enumerate(ids):
        raw = texts[i] if i < len(texts) else ""
        hrefs = [_clean(htmlmod.unescape(href)) for href in _HREF.findall(raw)]
        posts.append({
            "id": post_id,
            "ts": _post_ts(times[i] if i < len(times) else ""),
            "text": _strip_html(raw),
            "html": raw,
            "hrefs": hrefs,
        })
    posts.sort(key=lambda row: row["id"])
    return posts


def _cas_from_blob(blob):
    """Any base58 mint of 32-44 chars. Prefixes like ets_ and 15_etc_ do not hide it."""
    text = unquote(_clean(blob or ""))
    text = text.replace("ets_", " ").replace("etb_", " ").replace("etc_", " ")
    text = text.replace("ett_track_", " ").replace("track_", " ")
    found = []
    for ca in _CA.findall(text):
        if ca not in found:
            found.append(ca)
    return found


def _cas_from_href(href):
    """Pull a mint out of scanner, chart, and bot links. Host does not matter."""
    href = _clean(htmlmod.unescape(href or ""))
    if not href:
        return []
    parsed = urlparse(href)
    query = parse_qs(parsed.query or "")
    blobs = [href, parsed.path or "", parsed.query or ""]
    for values in query.values():
        blobs.extend(values)
    found = []
    for blob in blobs:
        for ca in _cas_from_blob(blob):
            if ca not in found:
                found.append(ca)
    return found


def _line_mentions(raw_html):
    """Tie each recap line to the CA in that same line's links."""
    rows = []
    for chunk in re.split(r"<br\s*/?>", raw_html or "", flags=re.I):
        hrefs = [_clean(htmlmod.unescape(href)) for href in _HREF.findall(chunk)]
        text = _strip_html(chunk)
        tickers = [item.upper() for item in _TICKER.findall(text)]
        cas = []
        for href in hrefs:
            for ca in _cas_from_href(href):
                if ca not in cas:
                    cas.append(ca)
        if not tickers and not cas:
            continue
        rows.append({
            "name": "",
            "ticker": tickers[0] if tickers else "",
            "cas": cas[:1],
            "partials": [],
            "links": hrefs,
            "claimed_mult": None,
            "claimed_raw": "",
        })
    return rows


def classify_post(post):
    """new_trending, recap, brag, or other. Only new_trending can lead to a call."""
    text = (post or {}).get("text") or ""
    if "New Trending" in text and ("🔥" in text or text.lstrip().startswith("🔥")):
        return "new_trending"
    if "Top Early Trending" in text:
        return "recap"
    import brag_block
    if brag_block.is_gain_text(text):
        return "brag"
    return "other"


def extract_mentions(post):
    """Pull coin name, ticker, CAs, links, and any claimed gain from one post."""
    text = post.get("text") or ""
    hrefs = list(post.get("hrefs") or [])
    if _SKIP_POST.search(text) and "New Trending" not in text and "is up" not in text:
        return []
    # CA links win. Visible-text mints are used only when the post has no CA link.
    full = []
    for href in hrefs:
        for ca in _cas_from_href(href):
            if ca not in full:
                full.append(ca)
    if not full:
        for ca in _cas_from_blob(text):
            if ca not in full:
                full.append(ca)
    tickers = [item.upper() for item in _TICKER.findall(text)]
    name = ""
    new_trend = re.search(r"🔥\s*(.+?)\s+New Trending", text)
    up = re.search(r"📈\s*(.+?)\s+is up", text)
    if new_trend:
        name = new_trend.group(1).strip()
    elif up:
        name = up.group(1).strip()
    claimed = None
    claimed_raw = ""
    mx = _CLAIM_X.search(text)
    mp = _CLAIM_PCT.search(text)
    if mx and ("is up" in text or "New Trending" not in text):
        claimed = float(mx.group(1))
        claimed_raw = mx.group(0)
    elif mp:
        pct = next(g for g in mp.groups() if g)
        claimed = 1.0 + float(pct) / 100.0
        claimed_raw = mp.group(0)
    mentions = []
    if full or name or tickers:
        if "Top Early Trending" in text:
            lined = _line_mentions(post.get("html") or "")
            if lined:
                has_ca = any(_cas_from_href(href) for href in hrefs)
                for row in lined:
                    row["post_has_ca"] = has_ca
                return lined
            # No HTML left: still do not zip tickers onto a shared CA list.
            for ticker in tickers:
                mentions.append({
                    "name": "",
                    "ticker": ticker,
                    "cas": [],
                    "partials": [],
                    "links": hrefs,
                    "claimed_mult": None,
                    "claimed_raw": "",
                })
            has_ca = any(_cas_from_href(href) for href in hrefs)
            for row in mentions:
                row["post_has_ca"] = has_ca
            return mentions
        # A single-coin post uses the CA from its own links, not every address in the text.
        if full:
            full = full[:1]
        partials = []
        if not full:
            for frag in _PARTIAL.findall(text):
                if frag.upper() in tickers or frag in ("New", "Trending"):
                    continue
                if len(frag) >= 8:
                    partials.append(frag)
        mentions.append({
            "name": name,
            "ticker": tickers[0] if tickers else "",
            "cas": full,
            "partials": partials[:3],
            "links": hrefs,
            "claimed_mult": claimed,
            "claimed_raw": claimed_raw,
            "post_has_ca": bool(full) or any(_cas_from_href(href) for href in hrefs),
        })
    return mentions


def _read_fast_state():
    try:
        with open(FAST_STATE) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_fast_state(last_post_id):
    data = _read_fast_state()
    data["last_post_id"] = int(last_post_id or 0)
    data["last_poll"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tmp = FAST_STATE + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(data, handle, indent=1)
        handle.write("\n")
    os.replace(tmp, FAST_STATE)


def fetch_preview(getter):
    """Plain HTTP GET of the public preview. Returns (html, error)."""
    try:
        page, err = getter(PREVIEW_URL)
    except Exception as exc:
        return None, type(exc).__name__
    if not page:
        return None, err or "empty"
    return page, None


def _pair_mc(pair):
    try:
        mc = pair.get("marketCap")
        if mc in (None, "", 0, 0.0):
            mc = pair.get("fdv")
        if mc in (None, "", 0, 0.0):
            return 0.0
        return float(mc)
    except (TypeError, ValueError):
        return 0.0


def _pair_vol(pair):
    vol = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    try:
        return float(vol.get("h24") or vol.get("h6") or vol.get("h1") or 0)
    except (TypeError, ValueError):
        return 0.0


def _pair_age_min(pair, now=None):
    created = _pair_created(pair)
    if created is None:
        return None
    now = time.time() if now is None else now
    return (now - created) / 60.0


def _move_mult(pair, mc_at_post, post_ts, now=None):
    """How far MC has moved since the channel post. None if it cannot be measured."""
    now = time.time() if now is None else now
    current = _pair_mc(pair)
    if mc_at_post and mc_at_post > 0 and current > 0:
        return current / float(mc_at_post)
    if not post_ts or current <= 0:
        return None
    pc = pair.get("priceChange") if isinstance(pair.get("priceChange"), dict) else {}
    age_min = (now - post_ts) / 60.0
    change = None
    if age_min <= 5:
        change = pc.get("m5")
    elif age_min <= 15:
        change = pc.get("m15") if pc.get("m15") is not None else pc.get("h1")
    elif age_min <= 60:
        change = pc.get("h1")
    elif age_min <= 360:
        change = pc.get("h6")
    else:
        change = pc.get("h24")
    try:
        change = float(change)
    except (TypeError, ValueError):
        return None
    if change <= -99:
        return None
    # price then = now / (1 + change). Move since then = now / then.
    return 1.0 + change / 100.0


def source_fresh(pair, mc_at_post=None, post_ts=None, metrics=None, extra_social=None, now=None):
    """SOL Early Trending call gates. Returns (ok, why)."""
    import postgate
    mc = _pair_mc(pair)
    age = _pair_age_min(pair, now=now)
    if mc <= 0 or mc > SOL_EARLY_MC_MAX:
        return False, f"sol early MC ${mc:,.0f} > ${SOL_EARLY_MC_MAX:,.0f}"
    if age is None or age >= SOL_EARLY_AGE_MAX_MINUTES:
        return False, f"sol early age {age and round(age)}m >= {SOL_EARLY_AGE_MAX_MINUTES:.0f}m"
    moved = _move_mult(pair, mc_at_post, post_ts, now=now)
    if moved is not None and moved > SOL_EARLY_MAX_POST_MOVE_MULT:
        return False, f"sol early moved {moved:.2f}x since post"
    if SOL_EARLY_REQUIRE_SOCIAL and not postgate.has_real_social(metrics, pair, extra_social):
        return False, "sol early no real social"
    return True, "ok"


def _pair_created(pair):
    created = pair.get("pairCreatedAt")
    if not isinstance(created, (int, float)) or isinstance(created, bool):
        return None
    return created / 1000.0 if created > 10_000_000_000 else float(created)


def _sol_pairs(pairs):
    out = []
    for pair in pairs or []:
        if not isinstance(pair, dict):
            continue
        if str(pair.get("chainId") or "").lower() != "solana":
            continue
        out.append(pair)
    return out


def _best_pair(pairs):
    best = None
    best_liq = -1
    for pair in _sol_pairs(pairs):
        liq = ((pair.get("liquidity") or {}).get("usd") or 0)
        try:
            liq = float(liq)
        except (TypeError, ValueError):
            liq = 0
        if best is None or liq > best_liq:
            best, best_liq = pair, liq
    return best


def resolve_mention(mention, post_ts, lookup_ca, search):
    """Resolve one mention. Returns (pair, reason). pair is None on skip."""
    cas = [ca for ca in (mention.get("cas") or []) if ca]
    if cas:
        pair = lookup_ca(cas[0])
        if pair:
            return pair, "full contract or link"
        return None, "full contract not found on DexScreener"
    if mention.get("post_has_ca"):
        return None, "post has a CA link but this entry has none"
    partials = mention.get("partials") or []
    ticker = (mention.get("ticker") or "").strip()
    name = (mention.get("name") or "").strip()
    query = ticker or name or (partials[0] if partials else "")
    if not query:
        return None, "no ticker, name, or contract"
    pairs = _sol_pairs(search(query))
    if partials:
        frag = partials[0]
        matched = []
        for pair in pairs:
            addr = str((pair.get("baseToken") or {}).get("address") or "")
            if frag in addr:
                matched.append(pair)
        mints = {str((p.get("baseToken") or {}).get("address") or "") for p in matched}
        if len(mints) == 1:
            return _best_pair(matched), "partial contract match"
        if not matched:
            return None, "partial contract matched no pair"
        return None, "partial contract matched several pairs"
    exact = []
    for pair in pairs:
        base = pair.get("baseToken") or {}
        sym = str(base.get("symbol") or "").lstrip("$")
        nm = str(base.get("name") or "")
        ticker_ok = ticker and sym.upper() == ticker.upper()
        name_ok = name and nm.lower() == name.lower()
        if not (ticker_ok or name_ok):
            continue
        created = _pair_created(pair)
        if created is None:
            continue
        if post_ts and created > post_ts + POST_SLACK_SEC:
            continue
        if post_ts and (post_ts - created) > RECENT_PAIR_HOURS * 3600:
            continue
        exact.append(pair)
    if not exact:
        return None, "no clear ticker or name match"
    mints = {str((p.get("baseToken") or {}).get("address") or "") for p in exact}
    if len(mints) > 1:
        return None, "competing coins share ticker or name"
    return exact[0], "exact ticker or name match"


def run(state, scanner, token, chat_id, dry_run, deadline=None):
    """One source pass. Never raises into the scan. Never posts a rejected coin."""
    log = getattr(scanner, "log", print)
    source_scorecard.ensure(state)
    book = state.setdefault("sol_early_trending", {})
    if not isinstance(book, dict):
        state["sol_early_trending"] = book = {}
    last_seen = int(book.get("last_post_id") or 0)
    fast = _read_fast_state()
    last_seen = max(last_seen, int(fast.get("last_post_id") or 0))

    def get_page(url):
        # HTML, not JSON. Short timeout, no Telegram token.
        try:
            scanner.STATS["http_calls"] = scanner.STATS.get("http_calls", 0) + 1
            resp = scanner.SESSION.get(url, timeout=HTTP_TIMEOUT, headers=scanner.UA)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}"
            return resp.text, None
        except Exception as exc:
            return None, type(exc).__name__

    page, err = fetch_preview(get_page)
    if not page:
        log("SOL Early Trending skipped:", err or "unreachable")
        return {"parsed": 0, "matched": 0, "skipped": 0, "passed": 0, "failed": 0, "posted": 0}

    posts = parse_preview(page)
    try:
        import brag_block
        for post in posts:
            if classify_post(post) in ("brag", "recap") or brag_block.is_gain_text(post.get("text") or ""):
                brag_block.harvest_post(state, post, SOURCE)
    except Exception:
        pass
    fresh = [post for post in posts if post["id"] > last_seen]
    stats = {"parsed": len(fresh), "matched": 0, "skipped": 0, "passed": 0, "failed": 0, "posted": 0}
    searches = 0
    safety_used = 0
    posted = 0
    distrusted = source_scorecard.is_distrusted(state, SOURCE)

    def lookup_ca(ca):
        data, _err = scanner.get_json(f"https://api.dexscreener.com/tokens/v1/solana/{ca}")
        if isinstance(data, list):
            return _best_pair(data)
        return None

    def search(query):
        nonlocal searches
        if searches >= SEARCH_CAP:
            return []
        searches += 1
        data, _err = scanner.get_json(
            "https://api.dexscreener.com/latest/dex/search",
            params={"q": query},
            tries=2,
        )
        if isinstance(data, dict):
            return data.get("pairs") or []
        return []

    newest = last_seen
    retries = book.setdefault("retry", [])
    if not isinstance(retries, list):
        book["retry"] = retries = []

    def remember_retry(ca, post, mc_at_post):
        now = time.time()
        retries[:] = [row for row in retries if isinstance(row, dict) and now - (row.get("ts") or 0) <= RETRY_KEEP_SEC]
        for row in retries:
            if row.get("ca") == ca:
                row["ts"] = now
                return
        retries.append({
            "ca": ca,
            "post_id": post.get("id"),
            "post_ts": post.get("ts"),
            "mc_at_post": mc_at_post,
            "ts": now,
        })

    work = []
    for post in fresh:
        newest = max(newest, post["id"])
        kind = classify_post(post)
        try:
            import brag_block
            if kind in ("brag", "recap") or brag_block.is_gain_text(post.get("text") or ""):
                brag_block.harvest_post(state, post, SOURCE)
        except Exception:
            pass
        mentions = extract_mentions(post)
        if not mentions:
            decisionlog.record(SOURCE, "", "", "skip", f"post {post['id']} has no coin mention")
            stats["skipped"] += 1
            continue
        for mention in mentions:
            work.append((post, mention, kind, False))
    now = time.time()
    kept_retry = []
    for row in retries:
        if not isinstance(row, dict) or not row.get("ca"):
            continue
        if now - (row.get("ts") or 0) > RETRY_KEEP_SEC:
            continue
        if row.get("ca") in (state.get("alerted") or {}):
            continue
        kept_retry.append(row)
        work.append((
            {"id": row.get("post_id"), "ts": row.get("post_ts"), "text": "New Trending", "hrefs": []},
            {"cas": [row["ca"]], "ticker": "", "name": "", "claimed_mult": None, "claimed_raw": ""},
            "new_trending",
            True,
        ))
    book["retry"] = kept_retry

    for post, mention, kind, is_retry in work:
            if deadline is not None and time.time() >= deadline:
                break
            if getattr(scanner, "over_budget", lambda: False)():
                break
            pair, why = resolve_mention(mention, post.get("ts"), lookup_ca, search)
            ticker = mention.get("ticker") or ""
            name = mention.get("name") or ""
            if not pair:
                stats["skipped"] += 1
                decisionlog.record(SOURCE, "", ticker or name, "skip", why)
                source_scorecard.record_mention(state, {
                    "source": SOURCE,
                    "post_id": post["id"],
                    "post_ts": post.get("ts"),
                    "name": name,
                    "ticker": ticker,
                    "ca": None,
                    "claimed_mult": mention.get("claimed_mult"),
                    "claimed_raw": mention.get("claimed_raw") or "",
                    "skip_reason": why,
                    "posted": False,
                    "post_type": kind,
                })
                continue
            stats["matched"] += 1
            ca = scanner.normalize_ca((pair.get("baseToken") or {}).get("address"))
            mc = _pair_mc(pair)
            liq = ((pair.get("liquidity") or {}).get("usd") if isinstance(pair.get("liquidity"), dict) else None)
            stored = source_scorecard.record_mention(state, {
                "source": SOURCE,
                "post_id": post["id"],
                "post_ts": post.get("ts"),
                "name": (pair.get("baseToken") or {}).get("name") or name,
                "ticker": (pair.get("baseToken") or {}).get("symbol") or ticker,
                "ca": ca,
                "mc_at_post": mc,
                "liq_at_post": liq,
                "claimed_mult": mention.get("claimed_mult"),
                "claimed_raw": mention.get("claimed_raw") or "",
                "posted": False,
                "post_type": kind,
            })
            mc_at_post = None
            if isinstance(stored, dict):
                mc_at_post = stored.get("mc_at_post")
            if is_retry:
                for row in kept_retry:
                    if row.get("ca") == ca and row.get("mc_at_post"):
                        mc_at_post = row.get("mc_at_post")
            if kind != "new_trending":
                reason = {"recap": "recap post", "brag": "brag post"}.get(kind, "not a new trending post")
                decisionlog.record(SOURCE, ca, ticker, "skip", reason)
                stats["skipped"] += 1
                continue
            if ca in (state.get("alerted") or {}):
                decisionlog.record(SOURCE, ca, ticker, "skip", "already called")
                stats["skipped"] += 1
                continue
            import brag_block
            if brag_block.blocked(state, ca):
                decisionlog.record(SOURCE, ca, ticker, "skip", "bragged_cas")
                stats["skipped"] += 1
                continue
            if distrusted:
                decisionlog.record(SOURCE, ca, ticker, "skip", "source auto-distrusted")
                stats["skipped"] += 1
                continue
            extra = None
            import postgate
            if not postgate.has_real_social({}, pair):
                extra = postgate.pump_socials(ca, getter=scanner.get_json)
            fresh_ok, fresh_why = source_fresh(pair, mc_at_post, post.get("ts"), extra_social=extra)
            if not fresh_ok:
                decisionlog.record(SOURCE, ca, ticker, "skip", fresh_why)
                stats["skipped"] += 1
                continue
            ok, pre_why, metrics = scanner.prefilter(ca, pair)
            metrics["source"] = SOURCE
            metrics["lane"] = SOURCE
            metrics["lane_tag"] = LANE_TAG
            if extra and (extra.get("twitter") or extra.get("telegram") or extra.get("website")):
                metrics["has_social"] = True
            if not ok:
                stats["failed"] += 1
                decisionlog.record(SOURCE, ca, metrics.get("sym"), "fail", pre_why)
                continue
            if safety_used >= SAFETY_CAP:
                decisionlog.record(SOURCE, ca, metrics.get("sym"), "skip", "safety cap this run")
                stats["skipped"] += 1
                continue
            safety_used += 1
            verdict, safe_why, info = scanner.safety_analyze(metrics)
            if verdict != "pass":
                stats["failed"] += 1
                decisionlog.record(SOURCE, ca, metrics.get("sym"), "fail", safe_why)
                continue
            stats["passed"] += 1
            decisionlog.record(SOURCE, ca, metrics.get("sym"), "pass", "ok")
            if scanner.deliver_alert(state, token, chat_id, metrics, info):
                posted += 1
                stats["posted"] += 1
                # Mark the mention as posted.
                for row in (state.get("source_scorecard") or {}).get("mentions") or []:
                    if isinstance(row, dict) and row.get("ca") == ca and row.get("post_id") == post["id"]:
                        row["posted"] = True
                book["retry"] = [row for row in (book.get("retry") or []) if row.get("ca") != ca]
            else:
                remember_retry(ca, post, mc_at_post)
    if newest > last_seen:
        book["last_post_id"] = newest
    book["last_fetch_ok"] = True
    _write_fast_state(book.get("last_post_id") or last_seen)
    log(
        f"SOL Early Trending: parsed {stats['parsed']} new posts, "
        f"matched {stats['matched']}, skipped {stats['skipped']}, "
        f"passed {stats['passed']}, failed {stats['failed']}, posted {stats['posted']}"
    )
    return stats


def price_lookup(scanner, cas, chains=None):
    """Batch DexScreener token lookup. Returns {ca: {mc, liq}}."""
    out = {}
    cas = [ca for ca in cas or [] if ca]
    chains = chains or {}
    grouped = {}
    for ca in cas:
        chain = chains.get(ca) or ("bsc" if str(ca).startswith("0x") else "solana")
        grouped.setdefault(chain, []).append(ca)
    for chain, group in grouped.items():
      for i in range(0, len(group), 30):
        chunk = group[i:i + 30]
        data, _err = scanner.get_json("https://api.dexscreener.com/tokens/v1/" + chain + "/" + ",".join(chunk))
        if not isinstance(data, list):
            continue
        for pair in data:
            if not isinstance(pair, dict):
                continue
            ca = scanner.normalize_ca((pair.get("baseToken") or {}).get("address"))
            mc = _pair_mc(pair)
            liq = None
            if isinstance(pair.get("liquidity"), dict):
                liq = pair["liquidity"].get("usd")
            prev = out.get(ca)
            if prev is None or (liq or 0) > (prev.get("liq") or 0):
                out[ca] = {"mc": mc if mc > 0 else None, "liq": liq}
    return out

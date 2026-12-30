"""Extra public Telegram call channels. Same CA-first resolver as SOL Early Trending.

Public t.me/s previews only. No Telegram token. Recap and brag posts are
scorecard-only and never post a call.
"""
from __future__ import annotations

import json
import os
import time

import decisionlog
import sol_early_trending as early
import source_scorecard

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "sources", "telegram_channels.json")
HTTP_TIMEOUT = 8
SEARCH_CAP = 8
SAFETY_CAP = 4


def load_channels():
    try:
        with open(CONFIG) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    rows = data.get("channels") if isinstance(data, dict) else data
    out = []
    for row in rows or []:
        if isinstance(row, dict) and row.get("id"):
            out.append(row)
    return out


def classify_post(post):
    text = ((post or {}).get("text") or "").lower()
    if any(mark in text for mark in ("recap", "leaderboard", "top early", "top 10", "top gainers")):
        return "recap"
    import brag_block
    if brag_block.is_gain_text(post.get("text") if isinstance(post, dict) else text):
        return "brag"
    if "new trending" in text or "ca:" in text or "$" in text:
        return "fresh"
    return "other"


def run(state, scanner, token, chat_id, dry_run, deadline=None):
    log = getattr(scanner, "log", print)
    stats = {}
    book = state.setdefault("telegram_channels", {})
    if not isinstance(book, dict):
        state["telegram_channels"] = book = {}
    for channel in load_channels():
        cid = channel["id"]
        source = "tg_" + cid
        source_scorecard.ensure(state)
        if source not in source_scorecard.SOURCES:
            source_scorecard.SOURCES = tuple(list(source_scorecard.SOURCES) + [source])
        stats[source] = _run_one(state, scanner, token, chat_id, dry_run, deadline, channel, source, book, log)
    return stats


def _run_one(state, scanner, token, chat_id, dry_run, deadline, channel, source, book, log):
    cid = channel["id"]
    row = book.setdefault(cid, {})
    last_seen = int(row.get("last_post_id") or 0)
    url = channel.get("url") or f"https://t.me/s/{cid}"
    try:
        resp = scanner.SESSION.get(url, timeout=HTTP_TIMEOUT, headers=scanner.UA)
        page = resp.text if resp.status_code == 200 else ""
    except Exception as exc:
        log(f"{source} skipped:", type(exc).__name__)
        return {"parsed": 0, "matched": 0, "passed": 0, "posted": 0, "skipped": 0}
    if not page:
        log(f"{source} skipped: unreachable")
        return {"parsed": 0, "matched": 0, "passed": 0, "posted": 0, "skipped": 0}
    parsed = early.parse_preview(page, channel=cid)
    if last_seen <= 0 and parsed:
        # First sight of a channel records the newest post and does not call old history.
        row["last_post_id"] = max(post["id"] for post in parsed)
        log(f"{source}: first poll, watching from post {row['last_post_id']}")
        return {"parsed": 0, "matched": 0, "passed": 0, "posted": 0, "skipped": 0, "failed": 0}
    posts = [post for post in parsed if post["id"] > last_seen]
    stats = {"parsed": len(posts), "matched": 0, "passed": 0, "posted": 0, "skipped": 0, "failed": 0}
    searches = 0
    safety_used = 0
    newest = last_seen
    distrusted = source_scorecard.is_distrusted(state, source)

    def lookup_ca(ca):
        data, _err = scanner.get_json(f"https://api.dexscreener.com/tokens/v1/solana/{ca}")
        if isinstance(data, list):
            return early._best_pair(data)
        return None

    def search(query):
        nonlocal searches
        if searches >= SEARCH_CAP:
            return []
        searches += 1
        data, _err = scanner.get_json("https://api.dexscreener.com/latest/dex/search", params={"q": query}, tries=1)
        if isinstance(data, dict):
            return data.get("pairs") or []
        return []

    for post in posts:
        newest = max(newest, post["id"])
        kind = classify_post(post)
        try:
            import brag_block
            if kind in ("brag", "recap") or brag_block.is_gain_text(post.get("text") or ""):
                brag_block.harvest_post(state, post, source)
        except Exception:
            pass
        mentions = early.extract_mentions(post)
        if not mentions:
            stats["skipped"] += 1
            continue
        for mention in mentions:
            if deadline is not None and time.time() >= deadline:
                break
            pair, why = early.resolve_mention(mention, post.get("ts"), lookup_ca, search)
            ticker = mention.get("ticker") or mention.get("name") or ""
            if not pair:
                stats["skipped"] += 1
                decisionlog.record(source, "", ticker, "skip", why)
                source_scorecard.record_mention(state, {
                    "source": source, "post_id": post["id"], "post_ts": post.get("ts"),
                    "ticker": ticker, "ca": None, "skip_reason": why, "posted": False,
                    "claimed_mult": mention.get("claimed_mult"), "claimed_raw": mention.get("claimed_raw") or "",
                    "post_type": kind,
                })
                continue
            stats["matched"] += 1
            ca = scanner.normalize_ca((pair.get("baseToken") or {}).get("address"))
            source_scorecard.record_mention(state, {
                "source": source, "post_id": post["id"], "post_ts": post.get("ts"),
                "name": (pair.get("baseToken") or {}).get("name") or "",
                "ticker": (pair.get("baseToken") or {}).get("symbol") or ticker,
                "ca": ca, "mc_at_post": early._pair_mc(pair),
                "claimed_mult": mention.get("claimed_mult"), "claimed_raw": mention.get("claimed_raw") or "",
                "posted": False, "post_type": kind,
            })
            if kind != "fresh":
                decisionlog.record(source, ca, ticker, "skip", "recap post" if kind == "recap" else "brag post" if kind == "brag" else "not a fresh call")
                stats["skipped"] += 1
                continue
            if ca in (state.get("alerted") or {}) or distrusted:
                stats["skipped"] += 1
                continue
            import brag_block
            if brag_block.blocked(state, ca):
                stats["skipped"] += 1
                decisionlog.record(source, ca, ticker, "skip", "bragged_cas")
                continue
            ok, pre_why, metrics = scanner.prefilter(ca, pair)
            metrics["source"] = source
            metrics["lane"] = source
            metrics["lane_tag"] = "Source: " + (channel.get("name") or cid)
            if not ok:
                import runstart
                rok, _rwhy = runstart.check(metrics, pair, state)
                if rok:
                    import big_runner
                    ok, pre_why, metrics = scanner.prefilter(ca, pair, big_runner.limits(metrics.get("mc")))
                    metrics["source"] = source
                    metrics["lane"] = "big_runner" if (metrics.get("mc") or 0) > 60_000 else source
                    metrics["lane_tag"] = "Source: " + (channel.get("name") or cid)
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
            if scanner.deliver_alert(state, token, chat_id, metrics, info):
                stats["posted"] += 1
    if newest > last_seen:
        row["last_post_id"] = newest
    log(f"{source}: parsed {stats['parsed']}, matched {stats['matched']}, passed {stats['passed']}, posted {stats['posted']}")
    return stats

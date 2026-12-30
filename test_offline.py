"""Offline checks. No network, no Telegram, no X."""
import json
import os
import tempfile
import time

import links
import narratives
import scanner
import followups
import templates
import trial
import welcome

CA = "38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump"
CA2 = "63SErNtBMa4oM2P2QFFu62YTzuNQCtxwBufH5rLHpump"


def test_thresholds_unchanged():
    assert scanner.MC_MIN == 8_000
    assert scanner.MC_MAX == 400_000
    assert scanner.DEX_MC_MAX == 1_500_000
    assert scanner.LIQ_MIN == 10_000
    assert scanner.DEX_LIQ_MIN == 10_000
    assert narratives.UNTWEETED_MIN_LIQ == 10_000
    assert narratives.RISKY_PUMP_MAX_LIQ == 20_000
    assert narratives.NON_CATALYST_MAX_MC == 100_000
    assert scanner.LIQ_MIN_PCT_OF_MC == 0.15
    assert scanner.AGE_MIN_MINUTES == 3
    assert scanner.AGE_MAX_MINUTES == 24 * 60
    assert scanner.MIN_SELLS_H1 == 10
    assert scanner.H1_CHANGE_MIN == 0.0
    assert scanner.BUY_SELL_RATIO_MIN == 1.1
    assert scanner.M5_SPIKE_MAX == 50.0
    assert scanner.DROP_FROM_HIGH_MAX == 30.0
    assert scanner.CREATOR_MAX_PCT == 3.0
    assert scanner.INSIDER_TOTAL_MAX_PCT == 10.0
    assert scanner.INSIDER_ONE_MAX_PCT == 10.0
    assert scanner.TOP_WALLET_MAX_PCT == 5.0
    assert scanner.DEX_TOP_WALLET_MAX_PCT == 5.0
    assert scanner.TOP10_MAX_PCT == 25.0
    assert scanner.LP_MIN_LOCKED_PCT == 90.0
    assert scanner.MAX_POSTS == 1


def test_extract_cas():
    text = (
        f"CA: {CA} https://pump.fun/coin/{CA2} "
        f"and wrapped {scanner.SOL_MINT} plus a signature "
        "5j7s6NiJS3JAkvgkoc18WVAxh2yB6eH6q7x2q1mN3pQ4rS5tU6vW7xY8zA9bC0dE1fG2hJ3kL4"
    )
    found = scanner.extract_cas(text)
    assert found == [CA2, CA]
    assert scanner.SOL_MINT not in found
    assert scanner.extract_cas("") == []


def test_mints_from_tweets():
    scanner.X_HITS.clear()
    scanner.X_META.clear()
    tweets = [{
        "id": "99",
        "text": "just aped",
        "public_metrics": {"impression_count": 5000},
        "entities": {"urls": [{"expanded_url": f"https://pump.fun/coin/{CA}"}]},
    }]
    assert scanner.mints_from_tweets(tweets) == [CA]
    assert scanner.X_HITS[CA] == "https://x.com/i/web/status/99"


def _tweet(tid, ca, **over):
    tweet = {"id": str(tid), "text": f"CA: {ca}", "author_id": f"user{tid}"}
    tweet.update(over)
    return tweet


def _age(minutes):
    return time.time() - minutes * 60


def test_tweet_traction():
    """Views gate only. Hasn't-run-yet and the holder/RugCheck ceilings stay put."""
    assert scanner.X_RECENT_SEARCH_DAYS == 7
    assert scanner.X_PAGES_PER_RUN == 2
    assert scanner.ALERTED_KEEP_DAYS >= scanner.X_RECENT_SEARCH_DAYS
    for age in (5, 60, 3 * 24 * 60, None):
        assert scanner.tweet_views_required(age) == 5_000
        assert scanner.tweet_engage_required(age) == 25
    assert scanner.TWEET_BIG_FOLLOWERS == 50_000
    assert scanner.TWEET_VERIFIED_FOLLOWERS == 20_000
    assert scanner.TWEET_BIG_FRESH_MINUTES == 30
    assert scanner.TWEET_LIMITS["h1_max"] == 100.0
    assert scanner.TWEET_LIMITS["h6_max"] == 250.0
    assert scanner.TWEET_LIMITS["h24_max"] == 400.0
    assert scanner.CREATOR_MAX_PCT == 3.0
    assert scanner.INSIDER_TOTAL_MAX_PCT == 10.0
    assert scanner.TOP_WALLET_MAX_PCT == 5.0
    assert scanner.LP_MIN_LOCKED_PCT == 90.0

    def quiet_pair(**over):
        pair = {
            "chainId": "solana",
            "baseToken": {"address": CA, "name": "N", "symbol": "N"},
            "quoteToken": {"address": scanner.SOL_MINT, "symbol": "SOL"},
            "priceUsd": "0.0001",
            "marketCap": 30_000,
            "liquidity": {"usd": 8_000},
            "pairCreatedAt": int(time.time() * 1000) - 30 * 60 * 1000,
            "priceChange": {"m5": 5, "h1": 20, "h6": 40, "h24": 80},
            "txns": {"h1": {"buys": 40, "sells": 20}, "m5": {"buys": 5, "sells": 2}},
            "volume": {"h1": 2_000},
        }
        pair.update(over)
        return pair

    ok, why, _m = scanner.prefilter(CA, quiet_pair(), scanner.TWEET_LIMITS)
    assert ok, why
    ok, why, _m = scanner.prefilter(CA, quiet_pair(priceChange={"m5": 5, "h1": 20, "h6": 900, "h24": 80}), scanner.TWEET_LIMITS)
    assert not ok and "already ran" in why, why

    def check(tweets, users=None, *, keep=True):
        scanner.X_HITS.clear()
        scanner.X_META.clear()
        found = scanner.mints_from_tweets(tweets, users)
        if keep:
            assert found == [CA], (found, scanner.X_META.get(CA))
            assert scanner.X_HITS[CA].startswith("https://x.com/i/web/status/")
        else:
            assert found == [], found
            assert CA not in scanner.X_HITS
        return scanner.X_META.get(CA) or {}

    # Tweet age does not change the bar: 5,000 summed views, or 25 likes+reposts when views are absent.
    old = 3 * 24 * 60
    check([_tweet(1, CA, public_metrics={"impression_count": 1_500}, created_timestamp=_age(5))], keep=False)
    check([_tweet(1, CA, public_metrics={"impression_count": 5_000}, created_timestamp=_age(5))])
    check([_tweet(1, CA, public_metrics={"impression_count": 4_999}, created_timestamp=_age(old))], keep=False)
    check([_tweet(1, CA, public_metrics={"impression_count": 5_000}, created_timestamp=_age(old))])
    check([_tweet(1, CA, public_metrics={"impression_count": 1_500})], keep=False)
    check([_tweet(1, CA, public_metrics={"like_count": 24}, created_timestamp=_age(5))], keep=False)
    check([_tweet(1, CA, public_metrics={"like_count": 20, "retweet_count": 5}, created_timestamp=_age(5))])
    check([_tweet(1, CA, public_metrics={"like_count": 24}, created_timestamp=_age(old))], keep=False)
    check([_tweet(1, CA, public_metrics={"like_count": 25}, created_timestamp=_age(old))])
    check([_tweet(1, CA, created_timestamp=_age(old))], keep=False)
    # a view count of zero is present, so likes do not fill in for it
    check([_tweet(1, CA, public_metrics={"impression_count": 0, "like_count": 100}, created_timestamp=_age(old))], keep=False)
    # the same post counted twice must not double its views
    check([
        _tweet(5, CA, public_metrics={"impression_count": 3_000}, created_timestamp=_age(old)),
        _tweet(5, CA, public_metrics={"impression_count": 3_000}, created_timestamp=_age(old)),
    ], keep=False)

    meta = check([
        _tweet(11, CA, public_metrics={"impression_count": 2_000}, created_timestamp=_age(old)),
        _tweet(22, CA, public_metrics={"impression_count": 3_000}, created_timestamp=_age(5)),
    ])
    assert meta["views"] == 5_000
    assert scanner.X_HITS[CA].endswith("/22")  # higher view count wins the link when neither is a big fresh post
    check([
        _tweet(11, CA, public_metrics={"impression_count": 2_000}, created_timestamp=_age(old)),
        _tweet(22, CA, public_metrics={"impression_count": 2_000}, created_timestamp=_age(old)),
    ], keep=False)

    small = {"user1": {"username": "small", "public_metrics": {"followers_count": 49_999}}}
    big = {"user1": {"username": "whale", "public_metrics": {"followers_count": 50_000}}}
    blue = {"user1": {"username": "blue", "verified": False, "verified_type": "blue", "public_metrics": {"followers_count": 20_000}}}
    blue_small = {"user1": {"username": "blue", "verified_type": "blue", "public_metrics": {"followers_count": 19_999}}}
    plain = {"user1": {"username": "plain", "public_metrics": {"followers_count": 20_000}}}
    low = {"public_metrics": {"impression_count": 10, "like_count": 1}, "created_timestamp": _age(5)}
    check([_tweet(1, CA, **low)], small, keep=False)
    meta = check([_tweet(1, CA, **low)], big)
    assert meta["handle"] == "whale" and meta["followers"] == 50_000
    check([_tweet(1, CA, **low)], blue)
    check([_tweet(1, CA, **low)], blue_small, keep=False)
    check([_tweet(1, CA, **low)], plain, keep=False)
    old_big = dict(low, created_timestamp=_age(31))
    check([_tweet(1, CA, **old_big)], big, keep=False)
    fresh_big = dict(low, created_timestamp=_age(29))
    check([_tweet(1, CA, **fresh_big)], big)
    # no timestamp: a large account is not treated as fresh
    check([_tweet(1, CA, public_metrics={"impression_count": 10})], big, keep=False)

    # fxtwitter shape: top-level views/likes and author.followers
    fx = {
        "id": "77",
        "text": f"CA: {CA}",
        "views": 5_000,
        "likes": 1,
        "created_timestamp": _age(3 * 24 * 60),
        "author": {"screen_name": "fxuser", "followers": 12},
    }
    meta = check([fx])
    assert meta["handle"] == "fxuser" and meta["views"] == 5_000
    fx_big = {
        "id": "78",
        "text": f"CA: {CA}",
        "views": 10,
        "created_timestamp": _age(8),
        "author": {"screen_name": "fxbig", "followers": 20_000, "verification": {"verified": True}},
    }
    meta = check([fx_big])
    assert meta["handle"] == "fxbig" and meta["verified"] is True
    # the big fresh post is the one we link, even if another post has more views
    other = _tweet(22, CA, public_metrics={"impression_count": 100}, created_timestamp=_age(5))
    meta = check([other, fx_big])
    assert scanner.X_HITS[CA].endswith("/78")
    assert meta["views"] == 110

    # a username string from an older user map still becomes the handle
    named = check(
        [_tweet(9, CA, public_metrics={"impression_count": 5_000}, created_timestamp=_age(70))],
        {"user9": "alpha"},
    )
    assert named["handle"] == "alpha"


def _quiet_pair(**over):
    pair = {
        "chainId": "solana",
        "baseToken": {"address": CA, "name": "Doge Coin", "symbol": "DOGE"},
        "quoteToken": {"address": scanner.SOL_MINT, "symbol": "SOL"},
        "priceUsd": "0.0001",
        "marketCap": 30_000,
        "liquidity": {"usd": 8_000},
        "pairCreatedAt": int(time.time() * 1000) - 30 * 60 * 1000,
        "priceChange": {"m5": 5, "h1": 20, "h6": 40, "h24": 80},
        "txns": {"h1": {"buys": 40, "sells": 20}, "m5": {"buys": 5, "sells": 2}},
        "volume": {"h1": 2_000},
    }
    pair.update(over)
    return pair


def test_catalyst_bypasses_ran_caps():
    """A fresh Elon/Trump/big-account post skips only the hasn't-run caps."""
    scanner.X_CATALYSTS.clear()
    scanner.X_HITS.clear()
    scanner.X_META.clear()
    scanner.X_REPUMP.clear()
    assert scanner.CATALYST_MAX_AGE_MIN == 30
    assert scanner.TWEET_LIMITS["h1_max"] == 100.0
    assert scanner.TWEET_LIMITS["h6_max"] == 250.0
    assert scanner.TWEET_LIMITS["h24_max"] == 400.0
    assert scanner.DROP_FROM_HIGH_MAX == 30.0
    assert scanner.M5_SPIKE_MAX == 50.0
    assert scanner.CREATOR_MAX_PCT == 3.0
    assert scanner.INSIDER_TOTAL_MAX_PCT == 10.0
    assert scanner.TOP_WALLET_MAX_PCT == 5.0
    assert scanner.LP_MIN_LOCKED_PCT == 90.0

    ran = _quiet_pair(priceChange={"m5": 5, "h1": 20, "h6": 900, "h24": 80})
    ok, why, _m = scanner.prefilter(CA, ran, scanner.TWEET_LIMITS)
    assert not ok and "already ran" in why, why
    elon = {"user42": {"username": "elonmusk", "public_metrics": {"followers_count": 10}}}
    scanner.mints_from_tweets([
        _tweet(42, CA, public_metrics={"impression_count": 10}, created_timestamp=_age(5), text=f"CA: {CA}"),
    ], elon)
    assert scanner.X_CATALYSTS and scanner.X_CATALYSTS[0]["header"] == "🔁 RE-PUMP — Elon tweeted again"
    scanner.X_HITS[CA] = scanner.X_CATALYSTS[0]["url"]
    limits, cat = scanner.tweet_limits_for(CA, "DOGE", "Doge Coin")
    assert cat and limits["h1_max"] is None and limits["h6_max"] is None and limits["h24_max"] is None
    assert limits["m5_buys_lead"] is True
    ok, why, _m = scanner.prefilter(CA, ran, limits)
    assert ok, why
    sells = _quiet_pair(priceChange={"m5": 5, "h1": 20, "h6": 900, "h24": 80},
                        txns={"h1": {"buys": 40, "sells": 20}, "m5": {"buys": 1, "sells": 4}})
    ok, why, _m = scanner.prefilter(CA, sells, limits)
    assert not ok and "5m buys" in why, why
    spike = _quiet_pair(priceChange={"m5": 55, "h1": 20, "h6": 900, "h24": 80})
    ok, why, _m = scanner.prefilter(CA, spike, limits)
    assert not ok and "spike" in why, why
    dump = _quiet_pair(priceChange={"m5": -35, "h1": 20, "h6": 900, "h24": 80})
    ok, why, _m = scanner.prefilter(CA, dump, limits)
    assert not ok and "dropped" in why, why

    scanner.X_CATALYSTS.clear()
    scanner.X_HITS.clear()
    small = {"user7": {"username": "small", "public_metrics": {"followers_count": 100}}}
    scanner.mints_from_tweets([
        _tweet(7, CA, public_metrics={"impression_count": 5000}, created_timestamp=_age(5)),
    ], small)
    assert scanner.X_CATALYSTS == []
    limits, cat = scanner.tweet_limits_for(CA, "DOGE", "Doge Coin")
    assert cat is None and limits["h6_max"] == 250.0

    scanner.X_CATALYSTS.clear()
    scanner.X_HITS.clear()
    scanner.mints_from_tweets([
        _tweet(8, CA, public_metrics={"impression_count": 10}, created_timestamp=_age(45), text=f"$DOGE {CA}"),
    ], {"user8": elon["user42"]})
    assert scanner.X_CATALYSTS == []

    scanner.X_CATALYSTS.clear()
    scanner.mints_from_tweets([
        _tweet(9, "no-mint-here", public_metrics={"impression_count": 10}, created_timestamp=_age(4), text="$DOGE is back"),
    ], {"user9": elon["user42"]})
    assert scanner.catalyst_for(CA, "DOGE", "Doge Coin")
    state = {"alerted": {CA: {"sym": "DOGE", "name": "Doge Coin", "ts": time.time(), "catalyst_ids": []}}, "checked": {}}
    assert CA in scanner.attach_repumps(state)
    state["alerted"][CA]["catalyst_ids"] = [scanner.X_CATALYSTS[0]["id"]]
    assert scanner.attach_repumps(state) == []
    state["alerted"][CA]["catalyst_ids"] = []
    state["checked"][CA] = {"ts": time.time(), "kind": "hard", "why": "top wallet"}
    assert scanner.attach_repumps(state) == []

    card = scanner.build_alert(
        {"ca": CA, "name": "Doge Coin", "sym": "DOGE", "mc": 30_000, "liq": 8_000, "h1": 20, "age_min": 40,
         "chain": "solana", "lane_tag": "🔁 RE-PUMP — Elon tweeted again"},
        {"holders": 40, "creator_pct": 1, "insiders": 1, "top_wallet": 1, "top10": 8,
         "bundle": "top 2 holders checked", "lp": "100% locked", "score": 5},
    )
    assert "🔁 RE-PUMP — Elon tweeted again" in card
    assert "Safety Check" in card

    # already posted (within the 7-day search) and recently checked coins are not candidates again
    now = time.time()
    posted = {"alerted": {CA: {"ts": now - 6 * 86400, "sym": "OLD"}}, "checked": {}}
    assert scanner._seen_ca(posted, CA)
    kept = scanner._recent(posted["alerted"], scanner.ALERTED_KEEP_DAYS * 86400, now)
    assert CA in kept
    gone = scanner._recent({CA2: {"ts": now - 15 * 86400, "sym": "GONE"}}, scanner.ALERTED_KEEP_DAYS * 86400, now)
    assert CA2 not in gone
    fresh_fail = {"alerted": {}, "checked": {CA: {"ts": now, "kind": "prefail", "why": "liq"}}}
    assert scanner._seen_ca(fresh_fail, CA)
    expired = {"alerted": {}, "checked": {CA: {"ts": now - 11 * 60, "kind": "prefail", "why": "liq"}}}
    assert not scanner._seen_ca(expired, CA)


def test_x_lookback_pages():
    """7-day window, two requests per scan, oldest hour first, then the next hour."""
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)
    start, end_cap = scanner.x_window(now)
    assert end_cap == now - timedelta(seconds=30)
    assert start == end_cap - timedelta(days=7) + timedelta(minutes=scanner.X_LOOKBACK_MARGIN_MINUTES)
    assert now - start < timedelta(days=7)
    slices = scanner.x_slices(now)
    assert slices[0][0] == start and slices[-1][1] == end_cap
    assert all(b > a and b - a <= timedelta(minutes=scanner.X_SLICE_MINUTES) for a, b in slices)
    state = {}
    assert scanner.x_backfill_slice(state, now) == slices[0]
    assert scanner.x_backfill_slice(state, now) == slices[1]
    assert state["x_slice"] == 2

    calls = []

    def fake_get(url, token, params):
        calls.append((url, params))
        return {
            "data": [{
                "id": "501",
                "text": f"CA: {CA}",
                "public_metrics": {"impression_count": 5000},
            }],
            "includes": {"users": []},
            "meta": {"result_count": 1},
        }, None

    os.environ.pop("TWITTERAPI_IO_KEY", None)
    orig_get, orig_cred, orig_t0 = scanner.x_get, scanner.x_credentials, scanner.T0
    orig_enabled = scanner.X_SEARCH_ENABLED
    scanner.X_SEARCH_ENABLED = True
    scanner.x_get = fake_get
    scanner.x_credentials = lambda: ("test-token", "")
    scanner.T0 = time.time()
    scanner.X_HITS.clear()
    scanner.X_META.clear()
    try:
        scan_state = {}
        assert scanner.x_hook({}, scan_state) == [CA]
        assert scanner.x_hook({}, scan_state) == [CA]
    finally:
        scanner.x_get = orig_get
        scanner.x_credentials = orig_cred
        scanner.T0 = orig_t0
        scanner.X_SEARCH_ENABLED = orig_enabled
    assert len(calls) == 4
    assert all(c[0].endswith("/2/tweets/search/recent") for c in calls)
    assert all(c[1]["max_results"] == 100 and "next_token" not in c[1] for c in calls)
    assert "end_time" not in calls[0][1] and "end_time" not in calls[2][1]
    assert calls[1][1]["start_time"] == calls[0][1]["start_time"]
    first_end = datetime.strptime(calls[1][1]["end_time"], "%Y-%m-%dT%H:%M:%SZ")
    first_start = datetime.strptime(calls[1][1]["start_time"], "%Y-%m-%dT%H:%M:%SZ")
    second_start = datetime.strptime(calls[3][1]["start_time"], "%Y-%m-%dT%H:%M:%SZ")
    assert first_end - first_start == timedelta(minutes=60)
    assert second_start - first_start == timedelta(minutes=60)
    assert scan_state["x_slice"] == 2


def _buy(text, url):
    return {"text": text, "url": url, "style": "success"}


def test_keyboard_layout():
    kb = links.vip_keyboard(CA, "https://dexscreener.com/solana/pair", "https://x.com/i/web/status/99")
    rows = kb["inline_keyboard"]
    assert rows[0][0]["text"] == "FOMO" and rows[0][0]["url"] == f"https://fomo.family/tokens/solana/{CA}?ref=d2op"
    assert rows[0][1]["text"] == "Phantom" and rows[0][1]["url"] == f"https://phantom.com/tokens/solana/{CA}"
    assert rows[1] == [{"text": "Axiom", "url": f"https://axiom.trade/t/{CA}?ref=d2op", "style": "success"}]
    assert rows[2] == [{"text": "💊 Buy on Pump.fun", "url": f"https://pump.fun/coin/{CA}", "style": "success"}]
    assert len(rows[2]) == 1
    assert rows[3] == [
        {"text": "📊 Chart", "url": "https://dexscreener.com/solana/pair"},
        {"text": "🛡️ RugCheck", "url": f"https://rugcheck.xyz/tokens/{CA}"},
    ]
    assert rows[4] == [{"text": "↗ Source", "url": "https://x.com/i/web/status/99"}]
    assert not any(b["text"] == "📤 Share" for row in rows for b in row)
    free = links.trade_keyboard(CA, include_share=True)
    assert free["inline_keyboard"][-1][0]["text"] == "📤 Share"
    assert scanner._TRADE_LOGOS[0][0] == "fomo.png"
    assert scanner._TRADE_LOGOS[1][0] == "phantom.png"
    assert scanner._TRADE_LOGOS[2][0] == "axiom.png"
    blob = json.dumps(kb)
    assert "jup.ag" not in blob
    assert "fomo.family/r/d2op" not in blob
    assert "axiom.trade/@d2op" not in blob
    assert f"fomo.family/tokens/solana/{CA}?ref=d2op" in blob
    os.environ["PHANTOM_ICON_EMOJI_ID"] = "5325536405093384220"
    marked = links.vip_keyboard(CA, "https://dexscreener.com/solana/pair")
    buy = [b for row in marked["inline_keyboard"] for b in row if b.get("url", "").startswith("https://phantom.com/tokens/solana/")][0]
    assert buy["icon_custom_emoji_id"] == "5325536405093384220"
    plain = links.without_button_styles(links.without_button_icons(marked))
    assert "icon_custom_emoji_id" not in json.dumps(plain)
    assert "style" not in json.dumps(plain)
    os.environ["PHANTOM_ICON_EMOJI_ID"] = "not-an-id"
    assert "icon_custom_emoji_id" not in json.dumps(links.vip_keyboard(CA))
    os.environ.pop("PHANTOM_ICON_EMOJI_ID", None)


def test_alert_text_and_photo_payload():
    m = dict(
        ca=CA, name="Jimmy <&>", sym="JIMMY", mc=83413, liq=40000, age_min=45,
        m5=2, h1=20, b1=100, s1=40, b5=1, s5=1, vol1h=12000, pair="p", dex="pumpswap",
        url="https://dexscreener.com/solana/p", quote=scanner.SOL_MINT, price=0.00001234,
        tweet_url="https://x.com/i/web/status/99", image="https://example.com/logo.png",
    )
    info = dict(
        holders=1200, creator_pct=1.2, insiders=2.0, top_wallet=3.0, top10=15.0,
        mint_off=True, freeze_off=True, lp="100% locked/burned (pumpswap)", score=10,
        bundle="top 19 holders checked, no same-balance or distributed bundle",
    )
    text = scanner.build_alert(m, info)
    assert "<code>" in text
    assert "Jimmy &lt;&amp;&gt;" in text
    assert "jup.ag" not in text
    assert "fomo.family/tokens" not in text
    assert "fxtwitter.com" in text
    assert "Market Stats" in text and "Safety Check" in text
    assert "1,200" in text
    assert "Safety" in text
    assert "BUY WITH ONLY HALF YOUR MONEY" not in text
    assert "Coin Info" in text and "Why It Was Created" in text
    assert "Unknown" in text
    assert "Best Coin of the Hour" not in text
    assert "fxtwitter.com" in text
    assert "Bundle" in text
    assert "none detected" not in text
    assert "minutes" in text
    assert f"Long term: {scanner.confidence(m, info)}% confident" in text
    import test_alert
    sent, _preview = test_alert.build(CA, {
        "chainId": "solana",
        "baseToken": {"name": "Jimmy <&>", "symbol": "JIMMY"},
        "priceUsd": "0.00001234",
        "marketCap": 83413,
        "liquidity": {"usd": 40000},
        "pairCreatedAt": int(time.time() * 1000) - 45 * 60 * 1000,
        "priceChange": {"m5": 2, "h1": 20},
        "txns": {"h1": {"buys": 100, "sells": 40}, "m5": {"buys": 1, "sells": 1}},
        "volume": {"h1": 12000},
        "pairAddress": "p",
        "dexId": "pumpswap",
        "url": "https://dexscreener.com/solana/p",
        "info": {"imageUrl": "https://example.com/logo.png"},
    }, info)
    assert sent.startswith("🧪 TEST ALERT — not a call\n")
    assert "minutes" in sent
    assert f"Long term: {scanner.confidence(m, info)}% confident" in sent
    labels = [b["text"] for row in links.vip_keyboard(CA, m["url"])["inline_keyboard"] for b in row]
    assert "💊 Buy on Pump.fun" in labels
    assert text.endswith("Not financial advice, DYOR.")
    assert "——— 🚀 MEME COIN LOUNGE RADAR ———" in text
    assert len(text) <= 1024
    other = dict(m, ca=CA2, source="dexscreener")
    text2 = scanner.build_alert(other, info)
    assert "Coin Info" in text2 and "Contract" in text2
    assert scanner.alert_variant(CA, 3) != scanner.alert_variant(CA2, 3) or text != text2
    method, payload = scanner.telegram_payload(
        text, "-100", links.vip_keyboard(CA, m["url"], m["tweet_url"]), m["image"]
    )
    assert method == "sendPhoto"
    assert payload["parse_mode"] == "HTML"
    assert payload["photo"] == m["image"]
    assert "jup.ag" not in json.dumps(payload)


def test_x_and_heartbeat_stay_quiet_without_config():
    os.environ.pop("X_BEARER_TOKEN", None)
    os.environ.pop("X_API_KEY", None)
    os.environ.pop("X_API_SECRET", None)
    os.environ.pop("TWITTERAPI_IO_KEY", None)
    scanner.X_SEARCH_ENABLED = False
    called = []
    orig_get = scanner.x_get
    scanner.x_get = lambda *_a, **_k: called.append(1) or ({}, None)
    try:
        assert scanner.x_hook({}) == []
        assert called == []
    finally:
        scanner.x_get = orig_get
    assert links.vip_chat_id() == "" or os.environ.get("TELEGRAM_CHAT_ID", "").strip() == links.vip_chat_id()


def _coin(**kw):
    base = dict(ca=CA, name="N", sym="N", mc=80_000, liq=16_000, age_min=40, m5=2, h1=12,
                b1=40, s1=20, vol1h=8000, socials={"twitter": True, "telegram": False, "website": True})
    base.update(kw)
    return base


def test_early_score_and_streak_defaults():
    young = _coin()
    old = _coin(age_min=20_000, b1=5, s1=20, socials={}, vol1h=0, h1=-5, liq=2000)
    assert scanner.early_runner_score(young) > scanner.early_runner_score(old)
    strong = _coin(age_min=10_000, b1=90, s1=20, mc=30_000)
    info = {"holders": 400}
    # A strong coin can outrank a merely-similar one once rug checks have passed.
    assert scanner.combined_pick_score(strong, info) > 0
    assert scanner.DEX_LIQ_MIN_PCT_OF_MC == 0.10
    assert scanner.DEX_VOL_MIN == 10_000
    assert scanner.LIQ_MIN_PCT_OF_MC == 0.15
    assert scanner.DEX_CHAINS == ("solana", "bsc", "base", "ink")
    assert "a" not in scanner._DEX_QUERIES and "robinhood" not in scanner._DEX_QUERIES
    assert "sell at least half at +30%" in templates.TAKE_PROFIT
    assert len(scanner.EXAMPLE_COINS) == 4
    os.environ["DEX_FALLBACK"] = "0"
    state = {}
    state["x_empty_streak"] = 2
    assert scanner.dex_fallback_enabled() is False
    os.environ.pop("DEX_FALLBACK", None)
    assert scanner.dex_fallback_enabled() is True
    assert scanner.dex_empty_limit() == 3
    assert scanner.dex_candidate_cap() == 250
    os.environ["DEX_FALLBACK_EMPTY_SCANS"] = "5"
    os.environ["DEX_FALLBACK_CANDIDATES"] = "80"
    assert scanner.dex_empty_limit() == 5
    assert scanner.dex_candidate_cap() == 80
    os.environ.pop("DEX_FALLBACK_EMPTY_SCANS", None)
    os.environ.pop("DEX_FALLBACK_CANDIDATES", None)


def test_milestones_teaser_and_levels():
    kinds = followups.new_milestones(100, 1000, {})
    assert kinds == ["2x", "3x", "5x", "10x"]
    assert followups.new_milestones(100, 350, {"2x": 1}) == ["3x"]
    text = followups.teaser_body({"chain": "solana", "mc": 80_000, "score": 12, "called_ts": time.time() - 600})
    assert "Solana" in text and "Safety checks passed" in text and "$50–150K" in text
    assert "10 minutes ago" in text
    assert CA not in text and "JIMMY" not in text
    os.environ["FOLLOW_LEVELS"] = "1"
    rec = {"mc": 100, "ts": 1_000, "sym": "N", "ca": CA}
    planned = followups.plan(rec, 140, 140, 1_000 + 600)
    assert any(p["kind"] == "tp" for p in planned)
    os.environ.pop("FOLLOW_LEVELS", None)
    quiet = followups.plan(rec, 140, 140, 1_000 + 600)
    assert not any(p["kind"] == "tp" for p in quiet)


def test_narrow_logo_strip():
    from PIL import Image
    src = Image.new("RGB", (251, 140), (8, 9, 14))
    out = scanner.stamp_trade_logos(src)
    assert out.size[0] >= scanner.MIN_ALERT_IMAGE_WIDTH
    assert scanner.labels_fit(out.size[0])
    slot = out.size[0] / 3
    font = scanner._trade_label_font(slot)
    for _fn, label in scanner._TRADE_LOGOS:
        assert font.getlength(label) <= slot - 20


def test_safety_lines_use_data():
    text = "\n".join(scanner.safety_lines({}))
    for line in text.splitlines():
        assert line.endswith("unknown"), line
    assert "none detected" not in text
    assert "burned" not in text.lower()
    full = "\n".join(scanner.safety_lines({
        "creator_pct": 1.2, "insiders": 2.0, "top_wallet": 3.0, "top10": 15.0,
        "mint_off": True, "freeze_off": True, "lp": "90% locked/burned (raydium)",
        "score": 4, "bundle": "same-balance bundle (6 of top 19 within +-5%)",
    }))
    assert "Dev: 1.2%" in full
    assert "Insiders: 2.0%" in full
    assert "same-balance bundle" in full
    assert "Biggest wallet: 3.0%" in full
    assert "Top 10: 15.0%" in full
    assert "Mint/freeze: off" in full
    assert "LP: 90% locked/burned (raydium)" in full
    assert "RugCheck: 4" in full
    hidden = "\n".join(scanner.safety_lines({
        "creator_pct": 0.0, "creator_known": False,
        "insiders": 0.0, "insiders_known": False,
        "top_wallet": 0.0, "top_wallet_known": False,
        "top10": 0.0, "top10_known": False,
        "mint_off": True, "mint_known": False,
        "freeze_off": True, "freeze_known": False,
        "score": None, "score_known": False,
        "bundle": None, "lp": None,
    }))
    assert hidden.count("unknown") >= 7
    assert "0.0%" not in hidden
    assert "Mint/freeze: off" not in hidden
    assert scanner.bundle_text([], [{"name": "same-balance bundle"}]) == "same-balance bundle"
    assert scanner.bundle_text([], None) is None
    clean = scanner.bundle_findings([1.0, 2.0, 3.0, 4.0])
    assert clean == []


def _pair(**over):
    now = int(time.time() * 1000)
    p = {
        "chainId": "solana",
        "dexId": "pumpswap",
        "pairAddress": "Pair111111111111111111111111111111111111111",
        "baseToken": {"address": CA, "name": "N", "symbol": "N"},
        "quoteToken": {"address": scanner.SOL_MINT, "symbol": "SOL"},
        "priceUsd": "0.0001",
        "marketCap": 80_000,
        "liquidity": {"usd": 20_000},
        "pairCreatedAt": now - 30 * 60 * 1000,
        "priceChange": {"m5": 2, "h1": 10},
        "txns": {"h1": {"buys": 40, "sells": 20}, "m5": {"buys": 5, "sells": 2}},
        "volume": {"h1": 15_000},
    }
    p.update(over)
    return p


def test_early_gates_and_fresh_flags():
    ok, why, m = scanner.prefilter(CA, _pair())
    assert ok, why
    assert m["c1"] == 10 and m["c5"] == 2 and m["v1"] == 15_000
    assert m["h1"] == m["c1"] and m["m5"] == m["c5"] and m["vol1h"] == m["v1"]
    assert m["b1"] == 40 and m["s1"] == 20 and m["b5"] == 5 and m["s5"] == 2
    missing = _pair()
    missing["priceChange"] = {}
    missing["volume"] = {}
    _ok, _why, missing_m = scanner.prefilter(CA, missing)
    assert missing_m["c1"] is None and missing_m["c5"] is None and missing_m["v1"] is None
    ok, why, _m = scanner.prefilter(CA, _pair(txns={"h1": {"buys": 40, "sells": 0}, "m5": {"buys": 1, "sells": 0}}))
    assert not ok and "sells" in why
    ok, why, _m = scanner.prefilter(CA, _pair(txns={"h1": {"buys": 40, "sells": 9}, "m5": {"buys": 1, "sells": 1}}))
    assert not ok and "sells" in why
    ok, why, _m = scanner.prefilter(CA, _pair(txns={"h1": {"buys": 10, "sells": 10}, "m5": {"buys": 1, "sells": 1}}))
    assert not ok and "buys/sells" in why
    ok, why, _m = scanner.prefilter(CA, _pair(marketCap=500_000))
    assert not ok and "MC" in why
    broad = scanner.prefilter(CA, _pair(marketCap=1_200_000, liquidity={"usd": 200_000}, volume={"h1": 120_000}), scanner.dex_gate())
    assert broad[0], broad[1]
    old = _pair(pairCreatedAt=int(time.time() * 1000) - 25 * 60 * 60 * 1000)
    ok, why, _m = scanner.prefilter(CA, old)
    assert not ok and "too old" in why
    assert scanner.prefilter(CA, old, scanner.dex_gate())[0]
    thin = _pair(volume={"h1": 5_000})
    ok, why, _m = scanner.prefilter(CA, thin)
    assert not ok and "liquidity" in why

    # tweeted coin that has not run: relaxed gates pass; one that already ran is rejected
    soft = _pair(marketCap=30_000, liquidity={"usd": 8_000}, volume={"h1": 2_000})
    ok, why, _m = scanner.prefilter(CA, soft, scanner.TWEET_LIMITS)
    assert ok or "liq" not in why, why
    ran = _pair(priceChange={"m5": 5, "h1": 20, "h6": 900, "h24": 900})
    ok, why, _m = scanner.prefilter(CA, ran, scanner.TWEET_LIMITS)
    assert not ok and "already ran" in why, why
    scanner.X_HITS.clear()
    scanner.FRESH_META.clear()
    assert scanner.unique_buyer_reason(CA) is None
    scanner.FRESH_META[CA] = {"buyers": 40, "buys": 80}
    assert "unique buyers" in scanner.unique_buyer_reason(CA)
    scanner.FRESH_META[CA] = {"buyers": 50, "buys": 400}
    assert "per unique buyer" in scanner.unique_buyer_reason(CA)
    scanner.FRESH_META[CA] = {"buyers": 50, "buys": 300}
    assert scanner.unique_buyer_reason(CA) is None

    assert scanner.graduation_block({}) is None
    assert scanner.graduation_block({"same_second": False, "deployer_prior": 4}) is None
    assert "same-second" in scanner.graduation_block({"same_second": True})
    assert "prior" in scanner.graduation_block({"deployer_prior": 20})
    assert scanner.graduation_block({"deployer_prior": None}) is None

    info = {"holders": 100, "top10": 10, "insiders": 1}
    base = _coin()
    plain = scanner.confidence(base, info)
    assert scanner.confidence(dict(base), info) == plain
    bumped = scanner.confidence(dict(base, deployer_prior=2), info)
    assert bumped == plain + 3
    assert scanner.confidence(dict(base, deployer_prior=19), info) == plain
    assert "half at +30%" in templates.TAKE_PROFIT


def _join(user, status_old, status_new, name, when, chat="-1006049348166"):
    return {
        "chat": {"id": chat},
        "date": when,
        "old_chat_member": {"status": status_old, "user": {"id": user}},
        "new_chat_member": {"status": status_new, "user": {"id": user}},
        "invite_link": {"name": name, "invite_link": f"https://t.me/+{name}"},
    }


def test_trial_rules_and_state():
    vip = "-1006049348166"
    now = 1_700_000_000
    state = {}
    decision = trial.decide_issue(state, 42, now)
    assert decision == {"action": "issue", "user_id": 42, "name": "trial-42"}
    payload = trial.invite_payload(vip, decision["name"], now)
    assert payload["member_limit"] == 1
    assert payload["expire_date"] == now + 24 * 3600
    assert payload["name"] == "trial-42"
    assert "creates_join_request" not in payload
    trial.record_issued(state, 42, "trial-42", now, "https://t.me/+one")
    assert trial.decide_issue(state, 42, now + 5 * 86400)["action"] == "already"
    assert trial.start_arg("/start@TweetCoinAlertsBot trial") == "trial"
    assert trial.apply_message(
        state, {"chat": {"type": "private"}, "text": "/start trial", "from": {"id": 42}}, now,
    )["action"] == "already"
    assert trial.apply_message(
        state, {"chat": {"type": "supergroup"}, "text": "/start trial", "from": {"id": 99}}, now,
    )["action"] == "skip"

    capped = {}
    for i in range(50):
        trial.record_issued(capped, 2000 + i, f"trial-{2000 + i}", now)
    assert trial.decide_issue(capped, 2000, now)["action"] == "already"
    assert trial.decide_issue(capped, 9999, now)["action"] == "capped"

    assert trial.apply_chat_member(state, _join(7, "left", "member", "stars-sub", now), vip, now) == "ignore"
    assert "7" not in trial.bucket(state)["members"]
    assert trial.apply_chat_member(
        state, _join(8, "left", "member", "trial-8", now, chat=-1005624075350), vip, now,
    ) == "ignore"
    assert trial.apply_chat_member(state, _join(42, "left", "member", "trial-42", now - 100), vip, now) == "trial"
    assert trial.bucket(state)["members"]["42"]["joined_at"] == now - 100
    assert trial.apply_chat_member(state, _join(42, "left", "member", "trial-42", now), vip, now) == "trial"
    assert trial.bucket(state)["members"]["42"]["joined_at"] == now - 100
    assert not trial.removal_due(trial.bucket(state)["members"]["42"], now)
    assert trial.removal_due(trial.bucket(state)["members"]["42"], now - 100 + 24 * 3600)

    book = {}
    trial.record_join(book, 1, "trial-1", "https://t.me/+a", now - 90000, "trial-1")
    trial.record_join(book, 2, "trial-2", "https://t.me/+b", now - 90000, "trial-2")
    trial.record_join(book, 3, "trial-3", "https://t.me/+c", now - 90000, "trial-3")
    trial.record_join(book, 5, "trial-5", "https://t.me/+e", now - 60, "trial-5")
    assert trial.apply_chat_member(book, _join(3, "kicked", "member", "stars-sub", now), vip, now) == "paid"
    assert trial.bucket(book)["members"]["3"]["status"] == "paid"
    assert "3" not in trial.users_to_remove(book, now)
    assert "5" not in trial.users_to_remove(book, now)
    assert "7" not in trial.users_to_remove(book, now)
    assert set(trial.users_to_remove(book, now)) == {"1", "2"}

    calls = []

    def api(method, payload):
        calls.append((method, dict(payload)))
        if method == "getChatMember" and payload["user_id"] == 2:
            return True, {"status": "administrator", "can_restrict_members": True}, ""
        if method == "getChatMember":
            return True, {"status": "member"}, ""
        return True, {}, ""

    trial.expire_members(book, "token", vip, now, False, True, api=api)
    bans = [item for item in calls if item[0] == "banChatMember"]
    unbans = [item for item in calls if item[0] == "unbanChatMember"]
    assert [item[1]["user_id"] for item in bans] == [1]
    assert len(unbans) == 1 and unbans[0][1]["only_if_banned"] is True
    assert unbans[0][1]["user_id"] == 1
    assert trial.bucket(book)["members"]["1"]["status"] == "removed"
    assert trial.bucket(book)["members"]["2"]["status"] == "admin"
    assert trial.bucket(book)["members"]["3"]["status"] == "paid"
    assert trial.bucket(book)["members"]["5"]["status"] == "trial"
    assert not trial.can_remove({"status": "creator"})
    assert not trial.can_remove({"status": "administrator"})
    assert trial.can_remove({"status": "member"})

    quiet = []
    trial.expire_members(book, "token", vip, now, True, True, api=lambda method, payload: quiet.append(method))
    assert quiet == []

    held = {}
    trial.record_join(held, 11, "trial-11", "https://t.me/+h", now - 90000, "trial-11")
    held_calls = []
    trial.expire_members(
        held, "token", vip, now, True, True,
        api=lambda method, payload: held_calls.append(method) or (True, {"status": "member"}, ""),
    )
    assert held_calls == []
    assert trial.bucket(held)["members"]["11"]["status"] == "trial"

    trial.remember_offset(book, [{"update_id": 4}, {"update_id": 9}])
    assert trial.bucket(book)["update_offset"] == 10
    book.setdefault("alerted", {})
    book.setdefault("checked", {})
    previous = scanner.STATE_PATH
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        scanner.STATE_PATH = path
        scanner.save_state(book)
        loaded = scanner.load_state()
    finally:
        scanner.STATE_PATH = previous
        os.remove(path)
    assert loaded["trial"]["update_offset"] == 10
    assert loaded["trial"]["members"]["3"]["status"] == "paid"
    assert loaded["trial"]["members"]["1"]["status"] == "removed"
    assert loaded["trial"]["issued"] == {}
    row = welcome.free_keyboard()["inline_keyboard"][0][0]
    assert row["text"] == "Free 24h VIP trial"
    assert row["url"] == "https://t.me/TweetCoinAlertsBot?start=trial"
    trial.run({}, "", True, vip)
    assert "FAIL" in trial.describe_rights("vip", {"status": "member"})
    assert "missing" in trial.describe_rights("vip", {"status": "administrator", "can_invite_users": False, "can_restrict_members": True})


def test_timeouts_budget_and_state():
    assert scanner.HTTP_TIMEOUT == 15
    assert scanner.RUN_BUDGET_SECONDS <= 180
    assert trial.GETUPDATES_TIMEOUT == 0
    calls = []

    def fake(url, timeout=12, tries=3, params=None, headers=None):
        calls.append(url)
        return [], None

    orig = scanner.get_json
    old_t0 = scanner.T0
    scanner.get_json = fake
    scanner.T0 = time.time() - 10_000
    try:
        assert scanner.fetch_pairs(["mint"] * 60) == {}
        assert calls == []
    finally:
        scanner.get_json = orig
        scanner.T0 = old_t0

    class Resp:
        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

    assert scanner.telegram_retry_after(Resp({"parameters": {"retry_after": 4}})) == 4
    assert scanner.telegram_retry_after(Resp({"parameters": {"retry_after": 90}})) == 15
    assert scanner.telegram_retry_after(Resp({})) == 3
    assert open(scanner.__file__).read().count("heartbeat: coin error") >= 4

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "state.json")
        previous = scanner.STATE_PATH
        scanner.STATE_PATH = path
        try:
            scanner.save_state({"alerted": {"a": {"ts": time.time(), "sym": "A"}}, "checked": {}})
            assert os.path.exists(path + ".bak")
            assert not os.path.exists(path + ".tmp")
            with open(path, "w") as f:
                f.write("{")
            loaded = scanner.load_state()
            assert loaded["alerted"]["a"]["sym"] == "A"
            os.remove(path + ".bak")
            loaded = scanner.load_state()
            assert loaded["alerted"] == {}
            assert loaded["checked"] == {}
        finally:
            scanner.STATE_PATH = previous

    with open("state.json") as f:
        original = json.load(f)
    snapshot = json.loads(json.dumps(original))
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "state.json")
        previous = scanner.STATE_PATH
        scanner.STATE_PATH = path
        try:
            scanner.save_state(snapshot)
            loaded = scanner.load_state()
        finally:
            scanner.STATE_PATH = previous
    assert set(loaded["alerted"]) == set(original["alerted"])
    assert set(loaded.get("call_log") or {}) == set(original.get("call_log") or {})
    assert loaded["trial"]["update_offset"] == original["trial"]["update_offset"]
    now = time.time()
    expect = {
        k for k, v in original["checked"].items()
        if isinstance(v, dict) and isinstance(v.get("ts"), (int, float)) and now - v["ts"] < 6 * 3600
    }
    assert set(loaded["checked"]) == expect


def test_getupdates_stays_a_short_poll():
    seen = {}

    class Resp:
        status_code = 200
        text = ""

        def json(self):
            return {"ok": True, "result": []}

    def fake_post(url, json=None, timeout=None):
        seen["json"] = json
        seen["timeout"] = timeout
        return Resp()

    orig = trial.SESSION.post
    old_deadline = trial._API_DEADLINE
    old_sleep = trial.time.sleep
    trial.SESSION.post = fake_post
    trial._API_DEADLINE = None
    trial.time.sleep = lambda _s: None
    try:
        ok, result, err = trial._api("token", "getUpdates", {"timeout": 50, "limit": 100})
        assert ok is True and result == [] and err == ""
        assert seen["json"]["timeout"] == 0
        assert seen["timeout"] <= 15
        calls = []

        class Limit:
            status_code = 429
            text = "slow down"

            def json(self):
                return {"ok": False, "parameters": {"retry_after": 2}, "description": "retry"}

        def limited(url, json=None, timeout=None):
            calls.append(timeout)
            if len(calls) == 1:
                return Limit()
            return Resp()

        trial.SESSION.post = limited
        ok, _result, err = trial._api("token", "sendMessage", {"chat_id": 1, "text": "hi"})
        assert ok is True and err == ""
        assert calls == [15, 15]
    finally:
        trial.SESSION.post = orig
        trial._API_DEADLINE = old_deadline
        trial.time.sleep = old_sleep


def test_rug_side_rules():
    """DLMM side pools, huge insider networks, and same-balance age. No network."""
    pump = {"marketType": "pump_fun_amm", "lp": {"baseUSD": 180000, "quoteUSD": 170000, "lpLockedPct": 100}}
    dlmm = {"marketType": "meteoraDlmm", "lp": {"baseUSD": 20000, "quoteUSD": 250000, "lpLockedPct": 0}}
    assert scanner.dlmm_side_pool([dlmm, pump]) is True
    only_dlmm = {"marketType": "meteoraDlmm", "lp": {"baseUSD": 400000, "quoteUSD": 400000, "lpLockedPct": 0}}
    dust_pump = {"marketType": "pump_fun_amm", "lp": {"baseUSD": 1000, "quoteUSD": 1000, "lpLockedPct": 100}}
    assert scanner.dlmm_side_pool([only_dlmm, dust_pump]) is False
    big, _known = scanner.insider_network_pcts(
        [{"size": 436, "currentHolding": 500}, {"size": 37, "currentHolding": 185}],
        1000,
    )
    assert big == [18.5]
    assert max(big) > scanner.INSIDER_ONE_MAX_PCT
    young = [0.50] * 8
    assert any("same-balance" in item for item in scanner.bundle_findings(young, age_min=None))
    assert any("same-balance" in item for item in scanner.bundle_findings(young, age_min=60))
    old = scanner.bundle_findings(young, age_min=8 * 24 * 60)
    assert not any("same-balance" in item for item in (old or []))
    spread = [0.40, 0.42, 0.44, 0.46, 0.48, 0.50, 0.52, 0.55, 0.58, 0.60, 0.62, 0.64]
    old_dist = scanner.bundle_findings(spread, age_min=30 * 24 * 60)
    assert any("distributed bundle" in item for item in (old_dist or []))


def test_candidate_merge_keeps_the_dedupe_set():
    """A bool must not replace the dedupe set, or the second mint crashes the run."""
    state = {"alerted": {}, "checked": {}}
    saved = (
        scanner._gecko_pages, scanner._dex_feed, scanner._collect_pumpdata,
        scanner.x_hook, scanner.attach_repumps,
    )

    def no_repump(_state):
        scanner.X_REPUMP.clear()
        return []

    scanner._gecko_pages = lambda *_a, **_k: []
    scanner._dex_feed = lambda *_a, **_k: ([], None)
    scanner._collect_pumpdata = lambda *_a, **_k: ([], None)
    scanner.x_hook = lambda *_a, **_k: [CA, CA2]
    scanner.attach_repumps = no_repump
    try:
        out, report = scanner.pull_candidates(state)
    finally:
        (
            scanner._gecko_pages, scanner._dex_feed, scanner._collect_pumpdata,
            scanner.x_hook, scanner.attach_repumps,
        ) = saved
    assert out == [CA, CA2]
    assert report["_dedup_total"] == 2


def test_watchdog_only_restarts_when_stale():
    import watchdog
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 11, 22, 30, tzinfo=timezone.utc)
    fresh = (now - timedelta(minutes=5)).isoformat()
    old = (now - timedelta(minutes=13)).isoformat()
    edge = (now - timedelta(minutes=12)).isoformat()
    assert watchdog.needs_restart(fresh, now) is False
    assert watchdog.needs_restart(edge, now) is False
    assert watchdog.needs_restart(old, now) is True
    assert watchdog.needs_restart("", now) is True
    assert watchdog.needs_restart("not-a-date", now) is True
    sha = "a" * 40
    here = {"id": 1, "head_sha": sha, "path": ".github/workflows/scan.yml"}
    older = {"id": 2, "head_sha": "b" * 40, "path": ".github/workflows/scan.yml"}
    assert watchdog.spare_healthy_scan(here, fresh, now, sha) is True
    assert watchdog.spare_healthy_scan(older, fresh, now, sha) is True
    assert watchdog.spare_healthy_scan(here, old, now, sha) is False
    scan = open(".github/workflows/scan.yml").read()
    assert "timeout --kill-after=15s 300 python -u scanner.py" in scan
    assert "4m30s" not in scan
    assert "timeout 8m" not in scan
    assert "group: scanner-loop-v2" in scan
    assert "group: scanner-loop\n" not in scan
    watch = open(".github/workflows/watchdog.yml").read()
    assert "actions: write" in watch
    assert "issues: write" in watch
    assert "TELEGRAM_BOT_TOKEN" not in watch
    assert "TELEGRAM_CHAT_ID" not in watch
    assert "group: watchdog-loop-v2" in watch
    assert "group: watchdog-loop\n" not in watch
    assert 'cron: "3-59/10 * * * *"' in watch
    assert "timeout --kill-after=5s 180s python3 watchdog.py" in watch
    assert watchdog.scan_run_id({"id": 5, "path": ".github/workflows/scan.yml", "name": "scan"}) == 5
    assert watchdog.scan_run_id({"id": 9, "path": ".github/workflows/watchdog.yml", "name": "watchdog"}) is None
    assert watchdog.scan_run_id({"id": 5, "name": "scan"}) == 5
    assert watchdog.scan_run_id({"id": False, "name": "scan"}) is None
    stale_30 = (now - timedelta(minutes=31)).isoformat()
    fresh_20 = (now - timedelta(minutes=20)).isoformat()
    assert watchdog.needs_restart(fresh_20, now) is True
    assert watchdog.needs_restart(fresh_20, now, watchdog.HEALTH_STALE_SECONDS) is False
    assert watchdog.needs_restart(stale_30, now, watchdog.HEALTH_STALE_SECONDS) is True
    history = []
    t0 = now.timestamp() - 36 * 60
    for i in range(7):
        history.append({"ts": t0 + i * 6 * 60, "warnings": ["X search failed"]})
    assert watchdog.sustained_api_failures({"history": history}, now=now) == ["x"]
    short = history[:3]
    assert watchdog.sustained_api_failures({"history": short}, now=now) == []
    mixed = list(history)
    mixed[-1] = {"ts": mixed[-1]["ts"], "warnings": ["scan gap 900s vs 5-minute schedule (2 missed)"]}
    assert watchdog.sustained_api_failures({"history": mixed}, now=now) == []
    runs = [
        {"id": 1, "path": ".github/workflows/scan.yml", "status": "completed",
         "conclusion": "cancelled", "updated_at": "2026-12-29T08:00:00Z"},
        {"id": 2, "path": ".github/workflows/scan.yml", "status": "completed",
         "conclusion": "failure", "updated_at": "2026-12-29T07:00:00Z"},
        {"id": 3, "path": ".github/workflows/scan.yml", "status": "completed",
         "conclusion": "timed_out", "updated_at": "2026-12-29T06:00:00Z"},
        {"id": 4, "path": ".github/workflows/watchdog.yml", "status": "completed",
         "conclusion": "failure", "updated_at": "2026-12-29T08:10:00Z"},
    ]
    assert watchdog.recent_scan_runs_failed(runs) is True
    runs[1]["conclusion"] = "success"
    assert watchdog.recent_scan_runs_failed(runs) is False
    old_call = (now - timedelta(hours=49)).isoformat()
    recent_call = (now - timedelta(hours=2)).isoformat()
    silent = {
        "last_run": fresh,
        "alerted": {"mint": {"called_at": old_call, "sym": "OLD"}},
        "scan_health": {"history": []},
    }
    findings = watchdog.health_findings(silent, now, runs=[])
    assert any(item.startswith("(d)") for item in findings)
    healthy = {
        "last_run": fresh,
        "alerted": {"mint": {"called_at": recent_call, "sym": "NEW"}},
        "call_log": {"mint": {"called_at": recent_call}},
        "scan_health": {"history": []},
    }
    assert watchdog.health_findings(healthy, now, runs=[]) == []
    stale_state = dict(healthy, last_run=stale_30)
    stale_findings = watchdog.health_findings(stale_state, now, runs=[])
    assert any(item.startswith("(a)") for item in stale_findings)
    src = open("watchdog.py").read()
    assert "api.telegram.org" not in src
    assert "notify_owner" not in src
    assert "scanner-health" in src


if __name__ == "__main__":
    test_thresholds_unchanged()
    test_extract_cas()
    test_mints_from_tweets()
    test_tweet_traction()
    test_catalyst_bypasses_ran_caps()
    test_x_lookback_pages()
    test_keyboard_layout()
    test_alert_text_and_photo_payload()
    test_x_and_heartbeat_stay_quiet_without_config()
    test_early_score_and_streak_defaults()
    test_milestones_teaser_and_levels()
    test_narrow_logo_strip()
    test_safety_lines_use_data()
    test_early_gates_and_fresh_flags()
    test_trial_rules_and_state()
    test_timeouts_budget_and_state()
    test_getupdates_stays_a_short_poll()
    test_watchdog_only_restarts_when_stale()
    test_candidate_merge_keeps_the_dedupe_set()
    test_rug_side_rules()
    print("offline tests ok")

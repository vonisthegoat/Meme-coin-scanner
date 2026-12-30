"""Offline SOL Early Trending parse, resolve, scorecard, and distrust checks."""
import source_scorecard
import sol_early_trending as src


HTML = """
<div class="tgme_widget_message" data-post="solearlytrending/10">
<time datetime="2026-12-29T08:00:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
🔥 Just Wuf New Trending<br>$WUF<br>
<a href="https://dexscreener.com/solana/7arUCAkCJEdfGRQBDHYt43cgxMa6w9Da2yJQHU2mpump">CHART</a>
</div></div>
<div class="tgme_widget_message" data-post="solearlytrending/11">
<time datetime="2026-12-29T08:10:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
📈 WUF is up 2X from Entry<br>$42K —&gt; $85K
</div></div>
<div class="tgme_widget_message" data-post="solearlytrending/12">
<time datetime="2026-12-29T08:11:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
💰 24hr Early Trending Stats<br>Join Premium
</div></div>
"""


def test_parse_and_extract():
    posts = src.parse_preview(HTML)
    assert [p["id"] for p in posts] == [10, 11, 12]
    first = src.extract_mentions(posts[0])
    assert first and first[0]["ticker"] == "WUF"
    assert first[0]["cas"] == ["7arUCAkCJEdfGRQBDHYt43cgxMa6w9Da2yJQHU2mpump"]
    claim = src.extract_mentions(posts[1])
    assert claim and claim[0]["claimed_mult"] == 2.0
    assert src.extract_mentions(posts[2]) == []
    assert src.classify_post(posts[0]) == "new_trending"
    assert src.classify_post(posts[1]) == "brag"
    recap = {"text": "🏆 Top Early Trending\n$FIDEL • 10X"}
    assert src.classify_post(recap) == "recap"


def test_resolve_rules():
    ca = "7arUCAkCJEdfGRQBDHYt43cgxMa6w9Da2yJQHU2mpump"
    pair = {
        "chainId": "solana",
        "pairCreatedAt": 1_767_000_000_000,
        "baseToken": {"address": ca, "symbol": "WUF", "name": "Just Wuf"},
        "volume": {"h24": 90_000},
        "liquidity": {"usd": 12_000},
        "marketCap": 42_000,
    }
    copy = dict(pair, baseToken={"address": "CopyMint111111111111111111111111111111111", "symbol": "WUF", "name": "Just Wuf"},
                volume={"h24": 10_000})

    def lookup(mint):
        return pair if mint == ca else None

    def search(_q):
        return [pair, copy]

    got, why = src.resolve_mention({"cas": [ca], "ticker": "WUF"}, 1_767_000_100, lookup, search)
    assert got is pair and "full" in why

    got, why = src.resolve_mention({"cas": [], "partials": [ca[:10]], "ticker": "WUF"}, 1_767_000_100, lookup, search)
    assert got is pair

    got, why = src.resolve_mention({"cas": [], "partials": [], "ticker": "WUF", "name": ""}, 1_767_000_100, lookup, lambda _q: [pair])
    assert got is pair and "exact" in why

    got, why = src.resolve_mention({"cas": [], "partials": [], "ticker": "WUF", "name": ""}, 1_767_000_100, lookup, search)
    assert got is None and "competing" in why

    close = dict(copy, volume={"h24": 80_000})
    got, why = src.resolve_mention(
        {"cas": [], "partials": [], "ticker": "WUF", "name": ""},
        1_767_000_100, lookup, lambda _q: [pair, close],
    )
    assert got is None and "competing" in why


def test_href_ca_and_recap_lines():
    pope = "6n4ev4EuFt4E782kJm4kg4D1ENVJmPCzwSA9WiqaGrHh"
    other = "8LfGm2V7n27JRxdNuJsWoWJxHCwtDGZUxU3SU1wpump"
    html = f"""
<div class="tgme_widget_message" data-post="solearlytrending/20">
<time datetime="2026-12-30T02:00:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
🏆 Top Early Trending<br>
🥇 Live Until 2027 | $2027 <a href="https://telegram.me/soul_scanner_bot?start=ets_{other}">chart</a><br>
🥈 Pope Leo XIV Dog | $MAX <a href="https://telegram.me/Soul_Sniper_Bot?start=15_etc_{pope}">chart</a><br>
</div></div>
"""
    post = src.parse_preview(html)[0]
    mentions = src.extract_mentions(post)
    by_ticker = {row["ticker"]: row["cas"] for row in mentions}
    assert by_ticker["MAX"] == [pope]
    assert by_ticker["2027"] == [other]
    assert src._cas_from_href(f"https://soulterminal.ai/token/{pope}") == [pope]
    assert src._cas_from_href(f"https://gmgn.ai/sol/token/{pope}") == [pope]
    assert src._cas_from_href(f"https://birdeye.so/token/{pope}?chain=solana") == [pope]
    assert src._cas_from_href(f"https://photon-sol.tinyastro.io/en/lp/{pope}") == [pope]
    assert src._cas_from_href(f"https://axiom.trade/meme/{pope}") == [pope]
    got, why = src.resolve_mention(
        {"cas": [], "ticker": "MAX", "post_has_ca": True},
        1_767_000_100, lambda _ca: None, lambda _q: [],
    )
    assert got is None and "CA link" in why


def test_source_fresh_gates():
    now = 1_800_000_000
    pair = {
        "marketCap": 36_000,
        "pairCreatedAt": (now - 18 * 60) * 1000,
        "priceChange": {"m5": 4, "h1": 20},
        "info": {"socials": [{"type": "twitter", "url": "https://x.com/selora"}], "websites": []},
    }
    ok, why = src.source_fresh(pair, 32_000, now - 120, now=now)
    assert ok, why
    old = dict(pair, marketCap=139_000)
    ok, why = src.source_fresh(old, 139_000, now - 120, now=now)
    assert not ok and "MC" in why
    moved = dict(pair, marketCap=70_000)
    # MC cap hits first at 70k. Use a 2x move still under the cap.
    moved = dict(pair, marketCap=58_000)
    ok, why = src.source_fresh(moved, 25_000, now - 120, now=now)
    assert not ok and "moved" in why
    bare = dict(pair, info={"socials": [], "websites": []})
    ok, why = src.source_fresh(bare, 32_000, now - 120, now=now)
    assert not ok and "social" in why


def test_scorecard_and_distrust():
    state = {}
    source_scorecard.ensure(state)
    now = 1_800_000_000
    for i in range(20):
        source_scorecard.record_mention(state, {
            "source": "sol_early_trending",
            "post_id": i,
            "post_ts": now - 25 * 3600,
            "ca": f"Mint{i}",
            "ticker": "AAA",
            "mc_at_post": 10_000,
            "peak_mc": 11_000,
            "current_mc": 1_000,
            "claimed_mult": 3.0,
            "resolved": True,
        })
        state["source_scorecard"]["mentions"][-1]["claim_verified"] = False
        state["source_scorecard"]["mentions"][-1]["mc_24h"] = 1_000
        state["source_scorecard"]["mentions"][-1]["peak_24h"] = 11_000
    scores = source_scorecard.refresh(state, now=now)
    row = scores["sol_early_trending"]
    assert row["resolved"] == 20
    assert row["win_rate"] == 0
    assert row["distrusted"] is True
    assert source_scorecard.is_distrusted(state, "sol_early_trending")
    # Recover: strong peaks, no rugs, claims verified.
    for item in state["source_scorecard"]["mentions"]:
        item["peak_mc"] = 20_000
        item["peak_24h"] = 20_000
        item["current_mc"] = 18_000
        item["mc_24h"] = 18_000
        item["claim_verified"] = True
    scores = source_scorecard.refresh(state, now=now)
    assert scores["sol_early_trending"]["distrusted"] is False
    assert source_scorecard.is_distrusted(state, "sol_early_trending") is False
    lines = source_scorecard.scoreboard_lines(state)
    assert any("sol_early_trending" in line for line in lines)


if __name__ == "__main__":
    test_parse_and_extract()
    test_resolve_rules()
    test_href_ca_and_recap_lines()
    test_source_fresh_gates()
    test_scorecard_and_distrust()
    print("sol early tests ok")

"""Offline narrative, reason-gate, tracking, health, and card checks. No network."""
import os
import time

import alertcard
import narratives
import scanner
from watcher import keywords


CA = "38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump"
POST_TS = 1_700_000_000.0


def _pair(sym="NBAND", name="Neural Band", created=None, socials=None, ca=CA):
    created_ms = int((created if created is not None else POST_TS + 600) * 1000)
    info = {"socials": socials or [], "websites": []}
    return {
        "chainId": "solana",
        "baseToken": {"address": ca, "symbol": sym, "name": name},
        "pairCreatedAt": created_ms,
        "info": info,
        "marketCap": 42_000,
        "liquidity": {"usd": 18_000},
        "volume": {"h1": 9_000},
        "priceChange": {"h1": 12},
    }


def _narrative(**over):
    rec = {
        "topic": "neuralband",
        "phrase": "Neural Band",
        "variants": keywords.phrase_variants("Neural Band"),
        "original_url": "https://x.com/maker/status/111",
        "post_id": "111",
        "author": "maker",
        "published_at": POST_TS,
        "first_seen_at": POST_TS,
        "text": "Introducing the Neural Band wearable",
        "cas": [],
        "history": [],
    }
    rec.update(over)
    return rec


def test_extraction_and_abbreviations():
    terms = narratives.extract_terms("Just announced the Neural Band wearable $NBAND")
    blob = " ".join(terms).lower()
    assert "neural" in blob or "neural band" in blob or "neuralband" in blob
    variants = narratives.phrase_variants("Neural Band")
    joined = {v.lower() for v in variants}
    assert "neural band" in joined
    assert "neuralband" in joined
    assert "nb" in joined
    assert narratives.terms_match_token("NBAND", "Neural Band", ["Neural Band"])
    assert narratives.terms_match_token("NB", "Something", ["Neural Band"])
    assert keywords.extract_narrative_terms("Hello Neural Band")


def test_verified_vs_unverified_links():
    rec = _narrative()
    # Name similarity alone is not enough.
    bare = _pair(sym="NRL", name="Neuralish", socials=[])
    ok, why = narratives.verify_link(rec, bare)
    assert ok is False
    assert "similarity" in why or "not a verified" in why

    # Created before the post: reject even with a social link.
    early = _pair(
        created=POST_TS - 3600,
        socials=[{"type": "twitter", "url": "https://x.com/maker/status/111"}],
    )
    ok, why = narratives.verify_link(rec, early)
    assert ok is False
    assert "after" in why

    # Socials link to the source post, created after: verified.
    linked = _pair(socials=[{"type": "twitter", "url": "https://x.com/maker/status/111"}])
    ok, why = narratives.verify_link(rec, linked)
    assert ok is True

    # CA in the source post, created after: verified.
    named = _narrative(cas=[CA], text=f"CA {CA} Neural Band")
    ok, why = narratives.verify_link(named, _pair(sym="ZZZ", name="Unrelated"))
    assert ok is True

    # Exact ticker + exact phrase, created after, not an impersonator.
    exact = _pair(sym="NBAND", name="Neural Band", socials=[])
    rec_exact = _narrative(phrase="Neural Band", variants=keywords.phrase_variants("Neural Band"))
    # phrase_variants includes Neural Band; exact name match.
    ok, why = narratives.verify_link(rec_exact, exact)
    assert ok is True

    # Unverified card line stays Unknown.
    assert narratives.why_created_sentence(rec, False) == "Unknown"
    assert "Unknown" != narratives.why_created_sentence(rec, True)


def test_must_have_a_reason_gate():
    state = {}
    narratives.ensure_state(state)
    junk = dict(ca=CA, name="RandomPump", sym="RND", source="fresh", lane="fresh",
                b1=20, s1=10, b5=8, s5=3, socials={})
    ok, why, _ = narratives.verifiable_reason(junk, state)
    assert ok is False
    assert "reason" in why

    tweeted = dict(junk, source="x", lane="tweet", tweet_url="https://x.com/i/web/status/9",
                   tweet_views=8000, tweet_handle="caller")
    ok, why, _ = narratives.verifiable_reason(tweeted, state)
    assert ok is True

    social = dict(junk, socials={"twitter": True, "telegram": False, "website": True},
                  dex="pumpswap", liq=60_000)
    ok, why, _ = narratives.verifiable_reason(social, state)
    assert ok is True

    burst = dict(junk, burst=True, lane="early")
    ok, why, _ = narratives.verifiable_reason(burst, state, info={"top_wallet": 2.0})
    assert ok is False
    assert "risky pump.fun" in why

    takeover = dict(junk, takeover=True, sources=["dex_takeovers"], dex="pumpswap", liq=60_000)
    ok, why, _ = narratives.verifiable_reason(takeover, state)
    assert ok is True

    elon = dict(junk, lane="elon_trump", tweet_url="https://x.com/elonmusk/status/1",
                tweet_handle="elonmusk", name="Doge")
    ok, why, _ = narratives.verifiable_reason(elon, state)
    assert ok is True

    impersonator = dict(junk, name="Official Elon", sym="ELON", socials={})
    ok, why, _ = narratives.verifiable_reason(impersonator, state)
    assert ok is False


def test_non_catalyst_mc_cap():
    """High-MC coins need a tweet/catalyst. Early entries under $100K still flow."""
    assert narratives.NON_CATALYST_MAX_MC == 100_000
    state = {}
    narratives.ensure_state(state)
    socials = {"twitter": True, "telegram": False, "website": True}
    high = dict(
        ca=CA, name="Declaude", sym="DECLAUDE", source="fresh", lane="fresh",
        mc=228_700, b1=20, s1=10, b5=8, s5=3, socials=socials,
        dex="pumpswap", liq=60_000,
    )
    ok, why, _ = narratives.verifiable_reason(high, state)
    assert ok is False
    assert "non-catalyst cap" in why
    assert "228,700" in why or "228700" in why.replace(",", "")

    high_pair = dict(high)
    high_pair.pop("mc")
    ok, why, _ = narratives.verifiable_reason(
        high_pair, state, pair={"marketCap": 228_700, "fdv": 228_700},
    )
    assert ok is False
    assert "non-catalyst cap" in why

    burst_high = dict(high, burst=True, lane="early", socials={})
    ok, why, _ = narratives.verifiable_reason(burst_high, state, info={"top_wallet": 2.0})
    assert ok is False
    assert "risky pump.fun" in why

    phantom_high = dict(high, lane="phantom", source="phantom")
    ok, why, _ = narratives.verifiable_reason(phantom_high, state)
    assert ok is False
    assert "non-catalyst cap" in why

    tweet_lane_no_tweet = dict(high, lane="tweet", source="x")
    ok, why, _ = narratives.verifiable_reason(tweet_lane_no_tweet, state)
    assert ok is False

    tweeted = dict(high, source="x", lane="tweet", tweet_url="https://x.com/i/web/status/9",
                   tweet_views=8000, tweet_handle="caller")
    ok, why, _ = narratives.verifiable_reason(tweeted, state)
    assert ok is True

    big_account = dict(high, tweet_url="https://x.com/whale/status/3", big_fresh=True)
    ok, why, _ = narratives.verifiable_reason(big_account, state)
    assert ok is True

    elon = dict(high, lane="elon_trump", tweet_url="https://x.com/elonmusk/status/1",
                tweet_handle="elonmusk", name="Doge")
    ok, why, _ = narratives.verifiable_reason(elon, state)
    assert ok is True

    takeover = dict(high, takeover=True, sources=["dex_takeovers"])
    ok, why, _ = narratives.verifiable_reason(takeover, state)
    assert ok is True

    verified = dict(high, narrative_verified=True, why_created="Created after @maker posted.")
    ok, why, _ = narratives.verifiable_reason(verified, state)
    assert ok is True

    rec = _narrative(cas=[CA], text=f"CA {CA} Neural Band")
    state["narratives"]["neuralband"] = rec
    linked = _pair(
        ca=CA, socials=[{"type": "twitter", "url": "https://x.com/maker/status/111"}],
    )
    linked["marketCap"] = 228_700
    named = dict(high, name="Neural Band", sym="NBAND", socials={})
    ok, why, matched = narratives.verifiable_reason(named, state, pair=linked)
    assert ok is True
    assert matched and matched.get("verified")

    low = dict(high, mc=80_000, name="EarlyFrog", sym="FROG")
    ok, why, _ = narratives.verifiable_reason(low, state)
    assert ok is True
    assert "organic buying" in why


def test_risky_pumpfun_needs_tweet():
    """Risky pump.fun coins need a verified tweet, narrative, or Elon/Trump catalyst."""
    assert narratives.RISKY_PUMP_MAX_LIQ == 20_000
    state = {}
    narratives.ensure_state(state)
    index_ca = "3oV5KNpDNz3sPzpmhsm25DjfqJL7zicXiPrrVC9epump"
    socials = {"twitter": True, "telegram": False, "website": True}
    index = dict(
        ca=index_ca, name="Index", sym="INDEX", source="early", lane="early",
        dex="pumpfun", mc=9_800, liq=None, burst=True, socials=socials,
        b1=20, s1=10, b5=8, s5=3,
    )
    ok, why, _ = narratives.verifiable_reason(index, state, info={"top_wallet": 2.0})
    assert ok is False
    assert "risky pump.fun" in why

    pumpfun = dict(index, lane="fresh", source="fresh")
    ok, why, _ = narratives.verifiable_reason(pumpfun, state)
    assert ok is False
    assert "risky pump.fun" in why

    thin = dict(
        ca=index_ca, name="Index", sym="INDEX", source="fresh", lane="fresh",
        dex="pumpswap", mc=50_000, liq=12_000, socials=socials,
        b1=20, s1=10, b5=8, s5=3,
    )
    ok, why, _ = narratives.verifiable_reason(thin, state)
    assert ok is False
    assert "risky pump.fun" in why

    takeover = dict(thin, takeover=True, sources=["dex_takeovers"])
    ok, why, _ = narratives.verifiable_reason(takeover, state)
    assert ok is False
    assert "risky pump.fun" in why

    tweeted = dict(index, tweet_url="https://x.com/i/web/status/9",
                   tweet_views=8000, tweet_handle="caller")
    ok, why, _ = narratives.verifiable_reason(tweeted, state)
    assert ok is True

    big_account = dict(index, tweet_url="https://x.com/whale/status/3", big_fresh=True)
    ok, why, _ = narratives.verifiable_reason(big_account, state)
    assert ok is True

    elon = dict(index, tweet_url="https://x.com/elonmusk/status/1",
                tweet_handle="elonmusk", name="Doge")
    ok, why, _ = narratives.verifiable_reason(elon, state)
    assert ok is True

    trump = dict(index, lane="elon_trump", tweet_url="https://x.com/realDonaldTrump/status/2",
                 tweet_handle="realdonaldtrump", name="MAGA")
    ok, why, _ = narratives.verifiable_reason(trump, state)
    assert ok is True

    rec = _narrative(cas=[index_ca], text=f"CA {index_ca} Neural Band")
    state["narratives"]["neuralband"] = rec
    linked = _pair(
        ca=index_ca, socials=[{"type": "twitter", "url": "https://x.com/maker/status/111"}],
    )
    named = dict(index, name="Neural Band", sym="NBAND", socials={})
    ok, why, matched = narratives.verifiable_reason(named, state, pair=linked)
    assert ok is True
    assert matched and matched.get("verified")

    verified = dict(index, narrative_verified=True, why_created="Created after @maker posted.")
    ok, why, _ = narratives.verifiable_reason(verified, state)
    assert ok is True

    graduated = dict(thin, liq=60_000, mc=80_000)
    ok, why, _ = narratives.verifiable_reason(graduated, state)
    assert ok is True
    assert narratives.risky_pumpfun(graduated) is False
    assert narratives.risky_pumpfun(index) is True
    assert narratives.risky_pumpfun(thin) is True


def test_tracking_dedupe_and_meaningful_update():
    state = {"alerted": {}}
    narratives.ensure_state(state)
    now = time.time()
    rec = narratives.track_coin(state, CA, {"mc": 20_000, "liq": 8_000, "vol1h": 4_000, "h1": 5,
                                            "holders": 80, "age_min": 12, "tweet_views": 100}, now=now)
    assert rec["first_seen_at"] == now
    assert rec["mc_at_discovery"] == 20_000
    assert rec["history"][-1]["mc"] == 20_000
    assert narratives.discovery_kind(rec) == "newly_discovered"

    narratives.mark_alerted_track(state, CA, {"mc": 20_000, "liq": 8_000, "vol1h": 4_000,
                                              "holders": 80, "tweet_views": 100}, now=now)
    state["alerted"][CA] = {"ts": now}
    allow, why = narratives.should_alert(state, CA, {"mc": 21_000, "liq": 8_100, "vol1h": 4_100,
                                                     "holders": 82, "tweet_views": 110})
    assert allow is False
    assert "duplicate" in why

    narratives.track_coin(state, CA, {"mc": 40_000, "liq": 12_000, "vol1h": 9_000, "h1": 40,
                                      "holders": 200, "tweet_views": 4000}, now=now + 300)
    allow, why = narratives.should_alert(state, CA, {"mc": 40_000, "liq": 12_000, "vol1h": 9_000,
                                                     "holders": 200, "tweet_views": 4000})
    assert allow is True
    assert "meaningful" in why

    trending = narratives.track_coin(state, CA + "x", {"mc": 180_000}, now=now)
    # invalid ca still stored by track_coin; discovery_kind uses MC.
    assert narratives.discovery_kind({"mc_at_discovery": 180_000}, {"mc": 190_000}) == "already_trending"


def test_scan_health_records_gaps_and_failures():
    state = {}
    narratives.ensure_state(state)
    t0 = 1_000_000.0
    warnings = narratives.record_scan_health(state, now=t0)
    assert warnings == []
    warnings = narratives.record_scan_health(
        state, now=t0 + 20 * 60, report={"dex_profiles": "fail HTTP 500"}, x_failed=True,
    )
    assert state["scan_health"]["missed_scans"] >= 1
    assert state["scan_health"]["x_search_failures"] >= 1
    assert state["scan_health"]["api_failures"].get("dex_profiles") >= 1
    assert any("gap" in item for item in warnings)
    assert any("X search failed" in item for item in warnings)
    printed = []
    narratives.emit_health(warnings, printer=lambda *a: printed.append(" ".join(str(x) for x in a)), actions=True)
    assert any(line.startswith("::warning::") for line in printed)


def test_dex_defaults_and_overrides():
    assert scanner.DEX_FALLBACK_EMPTY_SCANS == 3
    assert scanner.DEX_FALLBACK_CANDIDATES == 250
    os.environ.pop("DEX_FALLBACK_EMPTY_SCANS", None)
    os.environ.pop("DEX_FALLBACK_CANDIDATES", None)
    assert scanner.dex_empty_limit() == 3
    assert scanner.dex_candidate_cap() == 250
    os.environ["DEX_FALLBACK_EMPTY_SCANS"] = "4"
    os.environ["DEX_FALLBACK_CANDIDATES"] = "90"
    assert scanner.dex_empty_limit() == 4
    assert scanner.dex_candidate_cap() == 90
    os.environ.pop("DEX_FALLBACK_EMPTY_SCANS", None)
    os.environ.pop("DEX_FALLBACK_CANDIDATES", None)


def test_six_section_card_unknown_and_length():
    mint = CA
    metrics = dict(
        ca=mint, name="Radar Frog", sym="RFRG", chain="solana",
        mc=83400, liq=41000, vol1h=12000, h1=18, age_min=42,
        tweet_url="https://x.com/i/web/status/99", tweet_handle="devtrades",
        tweet_views=5400, tweet_text="hello radar",
    )
    info = dict(
        holders=860, creator_pct=1.2, creator_known=True, insiders=2.4, insiders_known=True,
        top_wallet=3.1, top_wallet_known=True, top10=16.0, top10_known=True,
        bundle="top 19 holders checked, no same-balance or distributed bundle",
        lp="100% locked/burned (pumpswap)", score=8, score_known=True, dev_sold=False,
    )
    text, preview = alertcard.build_card(metrics, info, confidence=54, lane_tag="🧠 PHANTOM SIGNAL")
    for section in ("Coin Info", "Market Stats", "Safety Check", "Tweet", "Why It Was Created", "Contract"):
        assert section in text
    assert "Unknown" in text
    assert "BUY WITH ONLY HALF YOUR MONEY" not in text
    assert f"<code>{mint}</code>" in text
    assert "Hold:" in text
    assert "Long term: 54% confident" in text
    assert "🧠 PHANTOM SIGNAL" in text
    assert preview.startswith("https://fxtwitter.com/")
    assert len(text) <= 1024
    verified = dict(metrics, why_created="Created after @maker posted about Neural Band.",
                    narrative_verified=True)
    text2, _ = alertcard.build_card(verified, info, confidence=40)
    assert "Created after @maker posted about Neural Band." in text2
    assert "Unknown" not in text2.split("Why It Was Created", 1)[-1][:80]


def test_offline_narrative_run_without_network():
    state = {}
    orig_watcher = narratives.load_watcher_posts
    narratives.load_watcher_posts = lambda path=None: []
    posts = [{
        "id": "111",
        "text": "Introducing the Neural Band wearable",
        "author": "maker",
        "url": "https://x.com/maker/status/111",
        "published_at": POST_TS,
        "views": 120,
        "likes": 10,
        "reposts": 2,
    }]

    def fake_x(query):
        assert "-is:retweet" in query
        return posts

    def fake_fetch(url, params=None, tries=2, timeout=12, headers=None):
        q = (params or {}).get("q") or ""
        if "neural" in q.lower() or q.lower() in ("nb", "nband", "neuralband"):
            return {"pairs": [_pair(socials=[{"type": "twitter", "url": "https://x.com/maker/status/111"}])]}, None
        return {"pairs": []}, None

    try:
        found = narratives.run(state, now=POST_TS + 60, fetch_json=fake_fetch, x_search=fake_x, gecko_pools=[])
        assert state["narratives"]
        rec = next(iter(state["narratives"].values()))
        assert rec["original_url"]
        assert rec["post_id"] == "111"
        assert rec["author"] == "maker"
        assert rec["history"]
        assert CA in found
        # Second scan can show growth from a low first view count.
        posts[0]["views"] = 900
        narratives.run(state, now=POST_TS + 360, fetch_json=fake_fetch, x_search=fake_x, gecko_pools=[])
        rec = next(iter(state["narratives"].values()))
        assert len(rec["history"]) >= 2
    finally:
        narratives.load_watcher_posts = orig_watcher


if __name__ == "__main__":
    test_extraction_and_abbreviations()
    test_verified_vs_unverified_links()
    test_must_have_a_reason_gate()
    test_non_catalyst_mc_cap()
    test_risky_pumpfun_needs_tweet()
    test_tracking_dedupe_and_meaningful_update()
    test_scan_health_records_gaps_and_failures()
    test_dex_defaults_and_overrides()
    test_six_section_card_unknown_and_length()
    test_offline_narrative_run_without_network()
    print("narrative tests ok")

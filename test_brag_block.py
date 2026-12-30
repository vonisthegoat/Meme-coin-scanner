"""Gain-post classifier and permanent brag blocklist."""
import time

import brag_block
import sol_early_trending as early
import tg_channels


CA = "6n4ev4EuFt4E782kJm4kg4D1ENVJmPCzwSA9WiqaGrHh"


def test_classifier_catches_any_gain():
    samples = [
        "📈 MAX is up 51X 📈",
        "PS3 is up 50%",
        "up 1.5X",
        "+50%",
        "1x",
        "up 80%",
        "2x",
        "100% up",
        "did 3x",
        "🚀 did 1.5x from entry",
        "N% up".replace("N%", "12%"),
        "$MAX • 51X",
    ]
    for text in samples:
        assert brag_block.is_gain_text(text), text
        assert early.classify_post({"text": text}) == "brag" or "•" in text
    assert not brag_block.is_gain_text("🔥 QUANTPERP New Trending\n📈 Vol: 1h: $56.7K\nBundles: 4 • 90% → 60.9%")
    assert early.classify_post({"text": "🔥 WUF New Trending"}) == "new_trending"
    assert tg_channels.classify_post({"text": "Called at $40k now at $200k"}) == "brag"
    assert tg_channels.classify_post({"text": "up 1.5X"}) == "brag"


def test_blocklist_from_ca_links_and_same_pass():
    html = f"""
<div class="tgme_widget_message" data-post="solearlytrending/20">
<time datetime="2026-12-30T02:00:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
🔥 Pope Leo XIV Dog New Trending<br>
<a href="https://telegram.me/soul_scanner_bot?start=ets_{CA}">chart</a>
</div></div>
<div class="tgme_widget_message" data-post="solearlytrending/21">
<time datetime="2026-12-30T02:01:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
📈 MAX is up 1.5X 📈<br>
<a href="https://soulterminal.ai/token/{CA}">chart</a>
</div></div>
"""
    posts = early.parse_preview(html)
    state = {}
    for post in posts:
        if early.classify_post(post) in ("brag", "recap") or brag_block.is_gain_text(post.get("text") or ""):
            brag_block.harvest_post(state, post, "sol_early_trending")
    assert brag_block.blocked(state, CA)
    row = state["bragged_cas"][CA]
    assert row["channel"] == "sol_early_trending"
    assert row["post_id"] == 21
    # Permanent: a later add does not replace or remove it.
    assert brag_block.add(state, CA, "tg_spydefi", time.time(), 9) is False
    assert state["bragged_cas"][CA]["channel"] == "sol_early_trending"


def test_recap_multiples_block_and_merge_keeps_union():
    other = "8LfGm2V7n27JRxdNuJsWoWJxHCwtDGZUxU3SU1wpump"
    html = f"""
<div class="tgme_widget_message" data-post="solearlytrending/30">
<time datetime="2026-12-30T03:00:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
🏆 Top Early Trending<br>
🥇 Live Until 2027 | $2027 • 100X <a href="https://t.me/Soul_Sniper_Bot?start=15_etc_{other}">chart</a><br>
🥈 Pope Leo XIV Dog | $MAX • 51X <a href="https://t.me/soul_scanner_bot?start=ets_{CA}">chart</a><br>
</div></div>
"""
    post = early.parse_preview(html)[0]
    state = {}
    brag_block.harvest_post(state, post, "sol_early_trending")
    assert brag_block.blocked(state, CA)
    assert brag_block.blocked(state, other)
    merged = brag_block.merge_books(state["bragged_cas"], {CA: {"ts": 1, "channel": "old"}})
    assert CA in merged and other in merged


def test_backfill_today_mentions():
    now = time.time()
    state = {
        "source_scorecard": {
            "mentions": [
                {"ca": CA, "post_ts": now, "post_type": "brag", "source": "sol_early_trending", "post_id": 21, "claimed_raw": "up 50%"},
                {"ca": "FreshMint1111111111111111111111111111111", "post_ts": now, "post_type": "new_trending", "source": "sol_early_trending"},
            ]
        }
    }
    added = brag_block.backfill_mentions(state, now=now)
    assert added == 1
    assert brag_block.blocked(state, CA)
    assert not brag_block.blocked(state, "FreshMint1111111111111111111111111111111")


if __name__ == "__main__":
    test_classifier_catches_any_gain()
    test_blocklist_from_ca_links_and_same_pass()
    test_recap_multiples_block_and_merge_keeps_union()
    test_backfill_today_mentions()
    print("brag block tests ok")

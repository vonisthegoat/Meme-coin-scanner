"""Offline checks for extra sources and Telegram channel config."""
import tg_channels
import extra_sources
import sol_early_trending as early


def test_channel_config():
    rows = tg_channels.load_channels()
    ids = [row["id"] for row in rows]
    assert ids == ["sol_early", "spydefi", "mad_apes_gambles", "SmugCalls", "malpa_call"]
    assert tg_channels.classify_post({"text": "Called at $40k now at $200k"}) == "brag"
    assert tg_channels.classify_post({"text": "up 80%"}) == "brag"
    assert tg_channels.classify_post({"text": "+50%"}) == "brag"
    assert tg_channels.classify_post({"text": "Top 10 recap"}) == "recap"
    assert tg_channels.classify_post({"text": "CA: 6n4ev4EuFt4E782kJm4kg4D1ENVJmPCzwSA9WiqaGrHh $MAX"}) == "fresh"


def test_preview_channel_and_bot_ca():
    ca = "6n4ev4EuFt4E782kJm4kg4D1ENVJmPCzwSA9WiqaGrHh"
    html = f"""
<div class="tgme_widget_message" data-post="spydefi/9">
<time datetime="2026-12-30T02:00:00+00:00"></time>
<div class="tgme_widget_message_text js-message_text">
New call $MAX <a href="https://t.me/spydefi_bot?start={ca}">chart</a>
</div></div>
"""
    posts = early.parse_preview(html, channel="spydefi")
    assert posts and posts[0]["id"] == 9
    mentions = early.extract_mentions(posts[0])
    assert mentions and mentions[0]["cas"] == [ca]


def test_fill_window():
    assert extra_sources.PUMP_FILL_MIN == 0.85
    assert extra_sources.PUMP_FILL_MAX == 0.99
    assert extra_sources.MIGRATION_MAX_AGE_MIN == 15.0
    # 76.75 SOL virtual is about 85% of the 30→85 SOL curve.
    fill = extra_sources.graduating_fill(coin={"complete": False, "virtual_sol_reserves": 76_750_000_000})
    assert fill is not None and 0.84 <= fill <= 0.86
    assert extra_sources.graduating_fill(coin={"complete": True}) == 1.0


if __name__ == "__main__":
    test_channel_config()
    test_preview_channel_and_bot_ca()
    test_fill_window()
    print("extra source tests ok")

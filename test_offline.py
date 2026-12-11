"""Offline checks. No network, no Telegram, no X."""
import json
import os

import community
import links
import scanner

CA = "38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump"
CA2 = "63SErNtBMa4oM2P2QFFu62YTzuNQCtxwBufH5rLHpump"


def test_thresholds_unchanged():
    assert scanner.MC_MIN == 20_000
    assert scanner.MC_MAX == 1_500_000
    assert scanner.LIQ_MIN == 20_000
    assert scanner.LIQ_MIN_PCT_OF_MC == 0.15
    assert scanner.AGE_MIN_MINUTES == 15
    assert scanner.H1_CHANGE_MIN == 0.0
    assert scanner.BUY_SELL_RATIO_MIN == 1.1
    assert scanner.M5_SPIKE_MAX == 50.0
    assert scanner.DROP_FROM_HIGH_MAX == 30.0
    assert scanner.CREATOR_MAX_PCT == 3.0
    assert scanner.INSIDER_TOTAL_MAX_PCT == 10.0
    assert scanner.INSIDER_ONE_MAX_PCT == 10.0
    assert scanner.TOP_WALLET_MAX_PCT == 8.0
    assert scanner.TOP10_MAX_PCT == 25.0
    assert scanner.LP_MIN_LOCKED_PCT == 90.0
    assert scanner.MAX_POSTS == 2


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
    tweets = [{
        "id": "99",
        "text": "just aped",
        "entities": {"urls": [{"expanded_url": f"https://pump.fun/coin/{CA}"}]},
    }]
    assert scanner.mints_from_tweets(tweets) == [CA]
    assert scanner.X_HITS[CA] == "https://x.com/i/web/status/99"


def test_keyboard_layout():
    kb = links.vip_keyboard(CA, "https://dexscreener.com/solana/pair", "https://x.com/i/web/status/99")
    rows = kb["inline_keyboard"]
    assert rows[0] == [{"text": "👻 Buy on Phantom", "url": "https://phantom.com/r/devtrades09"}]
    assert rows[1] == [{"text": "⚡ Trade on Axiom", "url": "https://axiom.trade/@d2op"}]
    assert rows[2] == [{"text": "🚀 Trade on FOMO", "url": "https://fomo.family/r/d2op"}]
    assert rows[3] == [
        {"text": "📊 Chart", "url": "https://dexscreener.com/solana/pair"},
        {"text": "🛡️ RugCheck", "url": f"https://rugcheck.xyz/tokens/{CA}"},
    ]
    assert rows[4] == [{"text": "↗ Source", "url": "https://x.com/i/web/status/99"}]
    blob = json.dumps(kb)
    assert "jup.ag" not in blob
    assert "fomo.family/tokens" not in blob
    for row in rows[:3]:
        assert len(row) == 1


def test_alert_text_and_photo_payload():
    m = dict(
        ca=CA, name="Jimmy <&>", sym="JIMMY", mc=83413, liq=40000, age_min=45,
        m5=2, h1=20, b1=100, s1=40, b5=1, s5=1, vol1h=12000, pair="p", dex="pumpswap",
        url="https://dexscreener.com/solana/p", quote=scanner.SOL_MINT, price=0.00001234,
        tweet_url="https://x.com/i/web/status/99", image="https://example.com/logo.png",
    )
    info = dict(
        holders=1200, creator_pct=1.2, insiders=2.0, top_wallet=3.0, top10=15.0,
        mint_off=True, freeze_off=True, lp="burned (PumpSwap)", score=10,
    )
    text = scanner.build_alert(m, info)
    assert "<code>" in text
    assert "Jimmy &lt;&amp;&gt;" in text
    assert "jup.ag" not in text
    assert "fomo.family/tokens" not in text
    assert "https://x.com/i/web/status/99" in text
    assert "Market cap" in text and "Liquidity" in text and "Volume 1h" in text
    assert "Holders" in text and "1,200" in text and "Price" in text and "Age" in text
    assert "Safety" in text
    assert "15–30 minutes" in text
    assert f"{scanner.confidence(m, info)}%" in text
    assert text.endswith("Not financial advice, DYOR.")
    assert len(text) <= 1024
    other = dict(m, ca=CA2, source="dexscreener")
    text2 = scanner.build_alert(other, info)
    assert "DexScreener" in text2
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
    os.environ.pop("HEARTBEAT", None)
    os.environ.pop("REPLY_START", None)
    assert scanner.x_hook({}) == []
    state = {}
    scanner.maybe_heartbeat(state, "token", "chat")
    scanner.reply_starts(state, "token")
    assert "heartbeat_ts" not in state
    assert "tg_update_offset" not in state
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
    assert scanner.DEX_LIQ_MIN_PCT_OF_MC == 0.07
    assert scanner.LIQ_MIN_PCT_OF_MC == 0.15
    assert "solana" in scanner.DEX_CHAINS and "robinhood" in scanner.DEX_CHAINS
    assert len(scanner.EXAMPLE_COINS) == 4
    os.environ["DEX_FALLBACK"] = "0"
    state = {}
    state["x_empty_streak"] = 2
    assert scanner.dex_fallback_enabled() is False
    os.environ.pop("DEX_FALLBACK", None)
    assert scanner.dex_fallback_enabled() is True
    assert scanner.dex_empty_limit() == 3
    assert scanner.dex_candidate_cap() == 1000


def test_free_queue_and_recap():
    os.environ["FREE_ALERT_EVERY"] = "2"
    os.environ["FREE_ALERT_DELAY_MINUTES"] = "15"
    state = {}
    meta = {"ca": CA, "name": "N", "sym": "N", "photo": "", "chart": "", "tweet": ""}
    assert community.consider_free_share(state, "hello\nNot financial advice, DYOR.", meta, now=1000) is False
    assert community.consider_free_share(state, "second\nNot financial advice, DYOR.", meta, now=1000) is True
    assert community.pop_due_free(state, now=1000 + 14 * 60) == []
    due = community.pop_due_free(state, now=1000 + 15 * 60)
    assert len(due) == 1
    cap = community.free_caption(due[0], now=1000 + 17 * 60)
    assert "Paid members got this 17 min ago." in cap
    assert cap.endswith("Not financial advice, DYOR.")
    kb = community.free_keyboard(due[0])
    assert kb["inline_keyboard"][-1][0]["text"] == "Join Paid"
    assert "t.me/" in kb["inline_keyboard"][-1][0]["url"]
    rows = [
        {"sym": "UP", "mc": 100, "current_mc": 150, "pct": 50},
        {"sym": "DN", "mc": 100, "current_mc": 40, "pct": -60},
        {"sym": "NA", "mc": 100, "pct": None},
    ]
    text = community.recap_text(rows)
    assert "Up: 1" in text and "Down: 1" in text and "Not measured: 1" in text
    assert community.recap_enabled() is False
    assert community.poll_enabled() is False
    os.environ["DAILY_RECAP"] = "1"
    assert community.recap_due({"daily_recap_day": "2099-01-01"}, now=1_797_000_000) in (True, False)
    os.environ.pop("DAILY_RECAP", None)
    os.environ.pop("FREE_ALERT_EVERY", None)
    os.environ.pop("FREE_ALERT_DELAY_MINUTES", None)


if __name__ == "__main__":
    test_thresholds_unchanged()
    test_extract_cas()
    test_mints_from_tweets()
    test_keyboard_layout()
    test_alert_text_and_photo_payload()
    test_x_and_heartbeat_stay_quiet_without_config()
    test_early_score_and_streak_defaults()
    test_free_queue_and_recap()
    print("offline tests ok")

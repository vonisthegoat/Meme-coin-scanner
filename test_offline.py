"""Offline checks. No network, no Telegram, no X."""
import json
import os
import time

import links
import scanner
import followups
import templates

CA = "38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump"
CA2 = "63SErNtBMa4oM2P2QFFu62YTzuNQCtxwBufH5rLHpump"


def test_thresholds_unchanged():
    assert scanner.MC_MIN == 20_000
    assert scanner.MC_MAX == 400_000
    assert scanner.DEX_MC_MAX == 1_500_000
    assert scanner.LIQ_MIN == 20_000
    assert scanner.LIQ_MIN_PCT_OF_MC == 0.15
    assert scanner.AGE_MIN_MINUTES == 5
    assert scanner.AGE_MAX_MINUTES == 24 * 60
    assert scanner.MIN_SELLS_H1 == 10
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
    tweets = [{
        "id": "99",
        "text": "just aped",
        "entities": {"urls": [{"expanded_url": f"https://pump.fun/coin/{CA}"}]},
    }]
    assert scanner.mints_from_tweets(tweets) == [CA]
    assert scanner.X_HITS[CA] == "https://x.com/i/web/status/99"


def _buy(text, url):
    return {"text": text, "url": url, "style": "success"}


def test_keyboard_layout():
    kb = links.vip_keyboard(CA, "https://dexscreener.com/solana/pair", "https://x.com/i/web/status/99")
    rows = kb["inline_keyboard"]
    assert rows[0] == [_buy("🚀 FOMO • BUY HERE", "https://fomo.family/r/d2op")]
    assert rows[1] == [_buy("👻 PHANTOM • BUY HERE", "https://phantom.com/r/devtrades09")]
    assert rows[2] == [_buy("⚡ AXIOM • BUY HERE", "https://axiom.trade/@d2op")]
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
    assert "fomo.family/tokens" not in blob
    os.environ["PHANTOM_ICON_EMOJI_ID"] = "5325536405093384220"
    marked = links.vip_keyboard(CA, "https://dexscreener.com/solana/pair")
    assert marked["inline_keyboard"][1][0]["icon_custom_emoji_id"] == "5325536405093384220"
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
    assert "https://x.com/i/web/status/99" in text
    assert "MC:" in text and "Liquidity" in text and "Volume 1h" in text
    assert "Holders" in text and "1,200" in text and "Price" in text and "Age" in text
    assert "Safety" in text
    assert text.startswith("BUY WITH ONLY HALF YOUR MONEY")
    assert "Bundle: top 19 holders checked" in text or "Bundle:" in text
    assert "none detected" not in text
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
    assert scanner.x_hook({}) == []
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
    assert scanner.DEX_CHAINS == ("solana",)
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
    assert scanner.dex_candidate_cap() == 1000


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
    ok, why, _m = scanner.prefilter(CA, _pair())
    assert ok, why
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


if __name__ == "__main__":
    test_thresholds_unchanged()
    test_extract_cas()
    test_mints_from_tweets()
    test_keyboard_layout()
    test_alert_text_and_photo_payload()
    test_x_and_heartbeat_stay_quiet_without_config()
    test_early_score_and_streak_defaults()
    test_milestones_teaser_and_levels()
    test_narrow_logo_strip()
    test_safety_lines_use_data()
    test_early_gates_and_fresh_flags()
    print("offline tests ok")

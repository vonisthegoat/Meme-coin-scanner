"""Offline SLR profile, last-second momentum gate, and 15m tracking."""
import os
import time

os.environ["POSTGATE_WAIT_SEC"] = "0"

import narratives
import postgate
import statsbook


CA = "GStktw8W5raASsbC3bh5h4sqeSgpCP5XTWTv96vopump"


def _slr(**over):
    row = dict(
        ca=CA, name="Selora", sym="SLR", mc=36_000, liq=18_000, age_min=18,
        c5=6.0, m5=6.0, b5=20, s5=10, v5=8_000, v1=40_000, b1=80, s1=40, h6=40,
        socials={"twitter": True, "telegram": False, "website": True},
    )
    row.update(over)
    return row


def _pair(**over):
    pair = {
        "chainId": "solana",
        "marketCap": 36_000,
        "priceUsd": "0.001",
        "pairCreatedAt": int(time.time() * 1000) - 18 * 60 * 1000,
        "liquidity": {"usd": 18_000},
        "priceChange": {"m5": 6, "m15": 10, "h1": 40, "h6": 40},
        "volume": {"m5": 8_000, "m15": 16_000, "h1": 40_000, "h6": 90_000},
        "txns": {"m5": {"buys": 20, "sells": 10}, "h1": {"buys": 80, "sells": 40}},
        "info": {"socials": [{"type": "twitter", "url": "https://x.com/OnSelora"}], "websites": []},
        "baseToken": {"address": CA, "symbol": "SLR", "name": "Selora"},
    }
    pair.update(over)
    return pair


def test_slr_profile_and_rejects():
    ok, why = postgate.slr_profile(_slr())
    assert ok, why
    ok, why = postgate.slr_profile(_slr(mc=139_000, sym="CLANK"))
    assert not ok and why.startswith("not_slr_profile")
    ok, why = postgate.slr_profile(_slr(mc=210_000, sym="FIDEL"))
    assert not ok and why.startswith("not_slr_profile")
    ok, why = postgate.slr_profile(_slr(liq=11_662))
    assert not ok and "liq" in why
    bare = _slr(socials={}, social_links=[])
    ok, why = postgate.slr_profile(bare, _pair(info={"socials": [], "websites": []}))
    assert ok, why
    narratives.set_x_data_unavailable(True)
    try:
        ok, why, _ = narratives.verifiable_reason(_slr(source="sol_early_trending", lane="sol_early_trending"), {})
        assert ok, why
        ok, why, _ = narratives.verifiable_reason(
            _slr(mc=139_000, name="CLANK", sym="CLANK", source="fresh", lane="runner",
                 h6=250, c5=-4, m5=-4, b5=5, s5=9), {},
        )
        assert ok is False
    finally:
        narratives.set_x_data_unavailable(False)
    tweeted = _slr(mc=180_000, tweet_url="https://x.com/i/web/status/9", tweet_views=8000, source="x", lane="tweet")
    ok, why, _ = narratives.verifiable_reason(tweeted, {})
    assert ok is True


def test_momentum_gate_and_recheck():
    state = {}
    first = postgate._pair_fields(_pair())
    ok, why = postgate.momentum_ok(first, state, CA)
    assert ok, why
    red = postgate._pair_fields(_pair(priceChange={"m5": -3, "h1": 10}))
    ok, why = postgate.momentum_ok(red, state, CA)
    assert not ok and why.startswith("fading")
    held = dict(first, price=0.0011, mc=37_000)
    ok, why = postgate.hold_ok(first, held)
    assert ok, why
    fell = dict(first, price=0.0009, mc=34_000)
    ok, why = postgate.hold_ok(first, fell)
    assert not ok and "fading" in why

    calls = {"n": 0}

    def getter(url, **_kwargs):
        calls["n"] += 1
        return [_pair()], None

    postgate.reset_waits()
    ok, why, _live = postgate.confirm(state, _slr(), getter=getter, sleeper=lambda _s: None)
    assert ok, why
    assert calls["n"] >= 1


def test_track_open_and_dump():
    state = {"alerted": {CA: {"ca": CA, "sym": "SLR", "mc": 36_000, "lane": "sol_early_trending"}}, "alert_stats": {"open": {}, "closed": []}}
    statsbook.record_alert(state, {"ca": CA, "sym": "SLR", "mc": 36_000, "lane": "sol_early_trending", "source": "sol_early_trending"})
    rec = state["alert_stats"]["open"][CA]
    rec["ts"] = time.time() - 15 * 60
    rec["peak_mc"] = None
    rec["last_mc"] = None
    filled = statsbook.track_open_prices(state, lambda cas: {CA: {"mc": None, "liq": 0.05}})
    assert filled == 1
    rec = state["alert_stats"]["open"][CA]
    assert rec["last_mc"] == 36_000
    assert rec["peak_mc"] == 36_000
    rec["ts"] = time.time() - 15 * 60
    rec.pop("mc_15m", None)
    rec.pop("dump_15m", None)
    rec["min_mc_15m"] = 36_000
    filled = statsbook.track_open_prices(state, lambda cas: {CA: {"mc": 27_000, "liq": 12_000}})
    assert filled == 1
    rec = state["alert_stats"]["open"][CA]
    assert rec["last_mc"] == 27_000
    assert rec["peak_mc"] == 36_000
    assert rec["mc_15m"] == 27_000
    assert rec["dump_15m"] is True
    assert state["alerted"][CA]["last_mc"] == 27_000


if __name__ == "__main__":
    test_slr_profile_and_rejects()
    test_momentum_gate_and_recheck()
    test_track_open_and_dump()
    print("postgate tests ok")

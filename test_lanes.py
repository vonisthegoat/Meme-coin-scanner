"""Lane rules with fake pairs. No network and no Telegram."""
import os
import tempfile
import time

os.environ["DECISION_LOG"] = os.path.join(tempfile.gettempdir(), "lane-decisions.json")
os.environ["DECISION_CSV"] = os.path.join(tempfile.gettempdir(), "lane-decisions.csv")
os.environ["STATS_PATH"] = os.path.join(tempfile.gettempdir(), "lane-stats.json")

import alertcard
import decisionlog
import early_runner
import holders
import narratives
import phantom_signal
import settings
import statsbook

CA = "38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump"
CA2 = "63SErNtBMa4oM2P2QFFu62YTzuNQCtxwBufH5rLHpump"
CURVE_MINT = "2GqU5XmeXxkkAUWNFYGJSsj9vWup3bybVmRCNz13pump"
CURVE = "7LYsx9MobffdYMpL4gviezXeAhxHJ49S6Fjn7qtq9NWs"


def _pair(**over):
    base = {
        "chainId": "solana",
        "dexId": "pumpswap",
        "pairAddress": "Pair111111111111111111111111111111111111111",
        "baseToken": {"address": CA, "name": "Radar", "symbol": "RAD"},
        "quoteToken": {"address": phantom_signal.SOL_MINT, "symbol": "SOL"},
        "priceUsd": "0.001",
        "marketCap": 200_000,
        "liquidity": {"usd": 180_000},
        "pairCreatedAt": int(time.time() * 1000) - 40 * 60 * 1000,
        "priceChange": {"m5": 4, "m15": 8, "h1": 12, "h6": 20},
        "txns": {
            "m5": {"buys": 40, "sells": 10},
            "h1": {"buys": 200, "sells": 80},
            "h6": {"buys": 600, "sells": 250},
        },
        "volume": {"m5": 8000, "h1": 40_000, "h6": 120_000},
        "info": {"socials": [{"type": "twitter", "url": "https://x.com/radar"}], "websites": [{"url": "https://radar.example"}]},
        "unique_buyers": 40,
        "m15": 8,
        "trade_age_s": 30,
    }
    base.update(over)
    return base


def test_holder_hard_block():
    caps = holders.limits()
    assert caps["single_max_pct"] == 5
    assert caps["top10_max_pct"] == 25
    ok, _why = holders.judge([4.0, 2, 1], 1.0, True, 3.0, True, caps)
    assert ok
    ok, why = holders.judge([6.0], 1.0, True, 1.0, True, caps)
    assert not ok and "top wallet" in why
    ok, why = holders.judge([4] * 10, 1.0, True, 1.0, True, caps)
    assert not ok and "top 10" in why
    ok, why = holders.judge([2, 1], 6.0, True, 1.0, True, caps)
    assert not ok and "creator" in why
    ok, why = holders.judge([2, 1], 1.0, True, 11.0, True, caps)
    assert not ok and "insider" in why
    ok, why = holders.judge([], 0, True, 0, True, caps)
    assert not ok and "unavailable" in why
    ok, why = holders.judge([1, 1], 0, False, 0, True, caps)
    assert not ok and "creator" in why
    ok, why = holders.judge([1, 1], 0, True, 0, False, caps)
    assert not ok and "insider" in why
    # A pool address is not a wallet, so the 40% pool does not trip the 5% rule.
    skip = holders.exclusion_set(CURVE_MINT, {"POOL"})
    pcts = holders.wallet_pcts(
        [{"address": "POOL", "owner": "POOL", "pct": 40}, {"address": "w", "owner": "wallet", "pct": 2}],
        skip,
    )
    assert pcts == [2]
    assert holders.bonding_curve_pda(CURVE_MINT) == CURVE
    assert CURVE in holders.exclusion_set(CURVE_MINT)
    assert holders.dev_sold([{"maker": "dev", "kind": "sell"}], "dev") is True
    assert holders.dev_sold([{"maker": "dev", "kind": "buy"}], "dev") is False
    assert holders.dev_sold(None, "dev") is None
    assert holders.fill_rate(30_000_000_000) == 0
    assert 0.8 < holders.fill_rate(30_000_000_000 + 85_000_000_000 * 0.85) < 0.9


def test_phantom_paths_and_no_chase():
    cfg = settings.section("phantom")
    assert cfg["liq_min_dex"] == 150000
    assert cfg["liq_min_social"] == 100000
    assert cfg["liq_min_dex"] > cfg["liq_min_social"]
    social = _pair(marketCap=200_000, liquidity={"usd": 120_000})
    row = phantom_signal.evaluate(social, cfg, enriched=True)
    assert row["ok"] and row["signal"] == "quiet_librarian"
    dex = _pair(liquidity={"usd": 180_000}, info={})
    row = phantom_signal.evaluate(dex, cfg, enriched=True)
    assert row["ok"] and row["signal"] == "carrier_pigeon"
    both = _pair()
    assert phantom_signal.evaluate(both, cfg, enriched=True)["signal"] == "combined"
    thin = _pair(liquidity={"usd": 90_000})
    assert not phantom_signal.evaluate(thin, cfg, enriched=True)["ok"]
    spike = _pair(priceChange={"m5": 30, "m15": 8, "h1": 12, "h6": 10}, m15=8)
    assert any("5m spike" in item for item in phantom_signal.evaluate(spike, cfg, enriched=True)["reasons"])
    spike15 = _pair(m15=55, priceChange={"m5": 4, "m15": 55, "h1": 12, "h6": 10})
    assert any("15m" in item for item in phantom_signal.evaluate(spike15, cfg, enriched=True)["reasons"])
    stale = _pair(trade_age_s=600)
    assert any("stale" in item for item in phantom_signal.evaluate(stale, cfg, enriched=True)["reasons"])
    missing = _pair()
    missing.pop("unique_buyers")
    assert any("unique buyers" in item for item in phantom_signal.evaluate(missing, cfg, enriched=True)["reasons"])
    dump = _pair(priceChange={"m5": -20, "m15": 1, "h1": 2, "h6": 2}, m15=1)
    assert any("off the" in item for item in phantom_signal.evaluate(dump, cfg, enriched=True)["reasons"])


def test_rank_is_not_volume_or_first_row():
    cfg = settings.section("phantom")
    cfg = dict(cfg, weights=dict(cfg["weights"], volume=0.01, buy=0.6))
    loud = _pair(
        marketCap=300_000, liquidity={"usd": 200_000},
        volume={"m5": 50000, "h1": 400_000, "h6": 900_000},
        txns={"m5": {"buys": 30, "sells": 8}, "h1": {"buys": 130, "sells": 100}, "h6": {"buys": 400, "sells": 300}},
        baseToken={"address": CA, "name": "Loud", "symbol": "LOUD"},
    )
    quiet = _pair(
        marketCap=180_000, liquidity={"usd": 160_000},
        volume={"m5": 4000, "h1": 30_000, "h6": 90_000},
        txns={"m5": {"buys": 50, "sells": 6}, "h1": {"buys": 240, "sells": 60}, "h6": {"buys": 700, "sells": 200}},
        baseToken={"address": CA2, "name": "Quiet", "symbol": "QUIET"},
    )
    decisionlog.reset_buffer()
    best, decisions = phantom_signal.choose([loud, quiet], cfg, enriched=True)
    assert best["ca"] == CA2
    assert best["liq"] < loud["liquidity"]["usd"] or best["score"] >= phantom_signal.evaluate(loud, cfg, True)["score"]
    assert decisions[0]["ca"] == CA
    assert best["ca"] != decisions[0]["ca"]
    none, _rows = phantom_signal.choose([_pair(liquidity={"usd": 1000})], cfg, enriched=True)
    assert none is None


def test_no_qualified_and_paper_exits():
    cfg = settings.section("paper")
    assert cfg["live_execution"] is False
    assert cfg["size_usd"] == 10
    assert cfg["stop_loss_pct"] == 15
    paper = {"open": None, "closed": [], "rejected": 0, "equity": 0.0, "peak_equity": 0.0, "max_drawdown_pct": 0.0}
    row = phantom_signal.evaluate(_pair(), settings.section("phantom"), enriched=True)
    assert phantom_signal.open_paper(paper, row, cfg, 1_000)[0]
    assert phantom_signal.open_paper(paper, row, cfg, 1_000)[0] is False
    # A large gain is not a take-profit.
    action, why = phantom_signal.mark_paper(
        paper, {"price": 0.002, "b5": 10, "s5": 2, "b1": 40, "s1": 10, "vol_h1": 50_000, "signals_ok": True},
        cfg, 1_000 + 60,
    )
    assert action == "hold" and paper["open"]
    action, why = phantom_signal.mark_paper(
        paper, {"price": 0.0008, "b5": 10, "s5": 2, "b1": 40, "s1": 10, "vol_h1": 50_000, "signals_ok": True},
        cfg, 1_100,
    )
    assert action == "close" and why == "stop" and paper["open"] is None
    assert paper["closed"][-1]["label"] == "PAPER"
    assert paper["closed"][-1]["return_pct"] <= -15
    # Seller takeover is a full exit. Re-open first.
    assert phantom_signal.open_paper(paper, row, cfg, 2_000)[0] is False  # duplicate mint
    row2 = phantom_signal.evaluate(
        _pair(baseToken={"address": CA2, "name": "Next", "symbol": "NEXT"}),
        settings.section("phantom"), enriched=True,
    )
    assert phantom_signal.open_paper(paper, row2, cfg, 2_000)[0]
    paper["open"]["last_vol_h1"] = 80_000
    action, why = phantom_signal.mark_paper(
        paper, {"price": 0.0011, "b5": 2, "s5": 9, "b1": 4, "s1": 12, "vol_h1": 10_000, "signals_ok": True},
        cfg, 2_100,
    )
    assert why == "seller takeover" and paper["open"] is None
    assert phantom_signal.open_paper(
        paper,
        phantom_signal.evaluate(_pair(baseToken={"address": "MintC1111111111111111111111111111111111", "name": "C", "symbol": "C"}), settings.section("phantom"), True),
        cfg, 3_000,
    )[0]
    action, why = phantom_signal.mark_paper(
        paper, {"price": 0.0012, "b5": 8, "s5": 2, "b1": 20, "s1": 5, "vol_h1": 10_000, "signals_ok": True},
        cfg, 3_000 + 24 * 3600,
    )
    assert why == "round end"
    state = {"paper": paper, "alert_stats": {"open": {}, "closed": []}, "alerted": {}}
    payload = statsbook.build_payload(state)
    assert payload["label"] == "PAPER"
    assert payload["live_execution"] is False
    assert payload["paper_account"]["closed_trades"] == 3
    assert "elon_trump" in payload["alert_performance"]
    assert "tweet" in payload["alert_performance"]
    assert "phantom" in payload["alert_performance"]
    assert "early" in payload["alert_performance"]


def test_early_lane_and_card():
    cfg = settings.section("early")
    assert cfg["mc_min"] == 5000 and cfg["mc_max"] == 120000
    assert cfg["mc_rise_checks"] == 1
    assert cfg["age_min_minutes"] == 2
    now = 10_000
    state = {}
    early_runner.remember(state, CA, 10_000, 20, 30, now)
    early_runner.remember(state, CA, 12_000, 28, 40, now + 300)
    metrics = {
        "ca": CA, "name": "Early", "sym": "EARLY", "mc": 12_000, "liq": 4_000,
        "h1": 15, "age_min": 8, "b5": 20, "s5": 6, "has_social": True,
    }
    ok, reasons, _score = early_runner.evaluate(metrics, state["early_seen"][CA], cfg, True, "", 0.4, False)
    assert ok, reasons
    bad, reasons, _score = early_runner.evaluate(metrics, state["early_seen"][CA], cfg, False, "top wallet 9.0% > 5%", 0.4, False)
    assert not bad and any("top wallet" in item for item in reasons)
    missing, reasons, _score = early_runner.evaluate(metrics, state["early_seen"][CA], cfg, True, "", None, None)
    assert any("fill rate unknown" in item for item in reasons)
    young = dict(metrics, age_min=1)
    assert any("minimum age" in item for item in early_runner.evaluate(young, state["early_seen"][CA], cfg, True, "", 0.4, None)[1])
    text, preview = alertcard.build_card(
        dict(metrics, chain="solana", tweet_url="https://x.com/someone/status/99", tweet_handle="someone",
             tweet_likes=3, tweet_reposts=None, tweet_views=None),
        {"holders": None, "creator_pct": 1, "creator_known": True},
        confidence=None, lane_tag=early_runner.TAG,
    )
    assert early_runner.TAG in text
    assert "BUY WITH ONLY HALF YOUR MONEY" not in text
    assert "Coin Info" in text and "Why It Was Created" in text
    assert "minutes" in text
    assert "Long term: —" in text
    assert "Holders —" in text
    assert preview.startswith("https://fxtwitter.com/someone/status/99")
    assert "—" in text
    clear = "\n".join(alertcard.safety_rows({
        "bundle": "top 19 holders checked, no same-balance or distributed bundle",
        "lp": "100% locked/burned (pumpswap)",
        "score": 8, "score_known": True,
        "creator_pct": 1.2, "creator_known": True,
        "insiders": 2.0, "insiders_known": True,
        "top_wallet": 3.0, "top_wallet_known": True,
        "top10": 16.0, "top10_known": True,
        "dev_sold": False,
    }))
    assert "✅ Bundle clear" in clear
    assert "✅ LP" in clear
    assert alertcard.mark_bundle("same-balance bundle (6 of top 19 within +-5%)")[0] == "❌"


def test_decision_log_and_elon_tag():
    for name in ("DECISION_LOG", "DECISION_CSV"):
        try:
            os.remove(os.environ[name])
        except OSError:
            pass
    decisionlog.reset_buffer()
    decisionlog.record("phantom", CA, "RAD", "fail", "liq under floor", 0.2)
    decisionlog.record("tweet", CA2, "ELON", "pass", "ok", 0.8)
    kept = decisionlog.flush()
    assert kept == 2
    stats_state = {"alerted": {}, "alert_stats": {"open": {}, "closed": []}}
    statsbook.record_alert(stats_state, {
        "ca": CA2, "sym": "ELON", "mc": 50_000, "lane": "tweet",
        "name": "Elon Cat", "tweet_text": "elon posted the ca",
    })
    row = stats_state["alert_stats"]["open"][CA2]
    assert row["source"] == "tweet" and row["elon_trump"] is True
    payload = statsbook.refresh(stats_state, now=time.time())
    assert payload["alert_performance"]["elon_trump"]["open"] == 1
    assert payload["alert_performance"]["tweet"]["open"] == 1


def test_lane_metrics_feed_untweeted_runner_gate():
    pair = _pair(
        marketCap=36_000, liquidity={"usd": 18_000},
        info={"socials": [{"type": "twitter", "url": "https://x.com/radar"}], "websites": []},
        priceChange={"m5": 8, "m15": 12, "h1": 125, "h6": 140},
        volume={"m5": 8_000, "h1": 47_000, "h6": 90_000},
        txns={"m5": {"buys": 20, "sells": 10}, "h1": {"buys": 180, "sells": 110},
              "h6": {"buys": 400, "sells": 220}},
    )
    early = early_runner._metrics(pair, int(time.time() * 1000))
    assert early["c1"] == 125 and early["c5"] == 8 and early["v1"] == 47_000
    assert early["b1"] == 180 and early["s1"] == 110 and early["b5"] == 20 and early["s5"] == 10
    phantom = phantom_signal._metrics_from_pair(pair, {"ca": CA, "sym": "RAD"}, {})
    assert phantom["c1"] == 125 and phantom["c5"] == 8 and phantom["v1"] == 47_000
    assert phantom["mc"] == 36_000 and phantom["liq"] == 18_000
    ok, why = narratives.untweeted_runner_profile(phantom, {})
    assert ok, why
    weak = dict(phantom, c5=-3, m5=-3, lane="phantom", source="phantom")
    ok, why, _ = narratives.verifiable_reason(weak, {})
    assert ok is False


def test_curve_burst_and_enrich():
    import struct, base64
    import curve
    cfg = settings.section("early")
    raw = bytes(8) + struct.pack("<5Q", 900, 60_000_000_000, 700, 30_000_000_000, 10**15) + bytes([0])
    st = curve.parse_curve(raw)
    assert st["virtual_sol_reserves"] == 60_000_000_000 and st["complete"] is False
    assert abs(curve.curve_fill(st) - 30 / 85) < 1e-6
    assert curve.curve_fill(dict(st, complete=True)) == 1.0
    assert curve.curve_fill(None) is None

    def fake(url, payload):
        if payload["method"] == "getAccountInfo":
            return {"result": {"value": {"data": [base64.b64encode(raw).decode(), "base64"]}}}
        return {"result": [{"blockTime": 1000 - i % 100, "err": None} for i in range(200)]}
    got = curve.curve_state(CURVE_MINT, transport=fake)
    assert got["address"] == CURVE

    # DMR on Dec 15: about 4 trades a minute, then 400+ in two minutes at about $8.6K.
    calm = [{"blockTime": 1000 - 130 - i * 15, "err": None} for i in range(20)]
    surge = [{"blockTime": 1000 - (i % 110), "err": None} for i in range(400)]
    assert curve.is_burst(curve.velocity_from_sigs(calm, 1000), cfg) is False
    assert curve.is_burst(curve.velocity_from_sigs(surge + calm, 1000), cfg) is True
    assert curve.is_burst(None, cfg) is None
    failed = [{"blockTime": 999, "err": {"x": 1}}] * 300
    assert curve.is_burst(curve.velocity_from_sigs(failed, 1000), cfg) is False

    state = {}
    now = time.time()
    early_runner.remember(state, CA, 11_000, None, 72, now)
    metrics = {"mc": 11_000, "age_min": 27, "b5": 0, "s5": 0, "has_social": False, "burst": None}
    hist = state["early_seen"][CA]
    _ok, reasons, _s = early_runner.evaluate(metrics, hist, cfg, True, "", 0.4, None)
    assert "no socials" in reasons and "no fast buy pressure" in reasons
    metrics["burst"] = True
    ok, reasons, _s = early_runner.evaluate(metrics, hist, cfg, True, "", 0.4, None)
    assert ok, reasons
    # A surge never overrides a holder block, missing fill, or a dev sell.
    assert not early_runner.evaluate(metrics, hist, cfg, False, "top wallet 9.0% > 5%", 0.4, None)[0]
    assert "fill rate unknown" in early_runner.evaluate(metrics, hist, cfg, True, "", None, None)[1]
    assert "dev sold" in early_runner.evaluate(metrics, hist, cfg, True, "", 0.4, True)[1]
    off = dict(cfg, socials_or_burst=False)
    assert "no socials" in early_runner.evaluate(metrics, hist, off, True, "", 0.4, None)[1]

    live = {"chainId": "solana", "mint": CA2, "baseToken": {"address": CA2}, "virtual_sol_reserves": 50_000_000_000,
            "dexId": "pumpfun", "info": {"socials": []}}
    seen = {"early_seen": {CURVE_MINT: [{"ts": now - 600, "mc": 18_000, "tx": 236, "buyers": None}]}}
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        return [
            {"chainId": "solana", "dexId": "pumpfun", "baseToken": {"address": CA2}, "liquidity": {"usd": 0},
             "txns": {"m5": {"buys": 90, "sells": 30}}, "info": {}},
            {"chainId": "solana", "dexId": "pumpswap", "baseToken": {"address": CURVE_MINT}, "liquidity": {"usd": 20000},
             "txns": {"m5": {"buys": 50, "sells": 10}}, "pairAddress": "P"},
        ], None
    out = {phantom_signal._sol_mint(p) or p.get("mint"): p for p in early_runner.enrich([live], seen, cfg, now, fetch)}
    assert len(calls) == 1 and CA2 in calls[0] and CURVE_MINT in calls[0]
    assert out[CA2]["txns"]["m5"]["buys"] == 90 and out[CA2]["virtual_sol_reserves"] == 50_000_000_000
    assert CURVE_MINT in out


if __name__ == "__main__":
    test_holder_hard_block()
    test_phantom_paths_and_no_chase()
    test_rank_is_not_volume_or_first_row()
    test_no_qualified_and_paper_exits()
    test_early_lane_and_card()
    test_lane_metrics_feed_untweeted_runner_gate()
    test_curve_burst_and_enrich()
    test_decision_log_and_elon_tag()
    print("lane tests ok")

"""Offline EVM checks for BSC, Base, and Ink. No network, no Telegram."""
import alertcard
import evm_safety
import ink_safety
import links
import narratives
import scanner

SOL = "38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump"
BSC = "0x5175eda29877384ac7bedd93f86154c4d59e7777"
BASE = "0x4200000000000000000000000000000000000006"
INK = "0x48041f42f403dbb5def3da39f03f444fdf89c3b2"
MIXED = "0x5175Eda29877384Ac7BedD93F86154c4D59E7777"
INK_MIXED = "0x48041f42F403dbB5deF3Da39F03f444fdF89C3B2"


def _clean_payload(ca=BSC, **over):
    row = {
        "is_honeypot": "0",
        "cannot_sell_all": "0",
        "cannot_buy": "0",
        "buy_tax": "0.02",
        "sell_tax": "0.02",
        "is_open_source": "1",
        "hidden_owner": "0",
        "can_take_back_ownership": "0",
        "selfdestruct": "0",
        "transfer_pausable": "0",
        "is_blacklisted": "0",
        "holder_count": "820",
        "creator_percent": "0.01",
        "holders": [
            {"address": "0x000000000000000000000000000000000000dead", "percent": "0.40",
             "is_contract": 0, "is_locked": 1, "tag": "Burn"},
            {"address": "0x1111111111111111111111111111111111111111", "percent": "0.18",
             "is_contract": 1, "is_locked": 0, "tag": "PancakeV2"},
            {"address": "0x2222222222222222222222222222222222222222", "percent": "0.03",
             "is_contract": 0, "is_locked": 0, "tag": ""},
            {"address": "0x3333333333333333333333333333333333333333", "percent": "0.02",
             "is_contract": 0, "is_locked": 0, "tag": ""},
        ],
        "lp_holders": [
            {"address": "0x000000000000000000000000000000000000dead", "percent": "1", "is_locked": 1},
        ],
    }
    row.update(over)
    return {"code": 1, "message": "OK", "result": {ca.lower(): row}}


def test_extract_evm_and_solana():
    text = (
        f"SOL {SOL} BSC {MIXED} Base https://dexscreener.com/base/{BASE} "
        f"Ink https://dexscreener.com/ink/{INK_MIXED} "
        f"and pump https://pump.fun/coin/{SOL}"
    )
    found = scanner.extract_cas(text)
    assert SOL in found
    assert MIXED.lower() in found
    assert BASE.lower() in found
    assert INK_MIXED.lower() in found
    assert MIXED not in found
    assert INK_MIXED not in found
    assert scanner.extract_cas("") == []
    assert scanner.valid_evm_ca(MIXED)
    assert scanner.normalize_ca(MIXED) == MIXED.lower()
    assert scanner.normalize_ca(INK_MIXED) == INK
    assert scanner.valid_for_chain(INK_MIXED, "ink")


def test_clean_bsc_and_base_pass():
    for chain, ca in (("bsc", BSC), ("base", BASE.lower())):
        verdict, why, info = evm_safety.judge(_clean_payload(ca), ca, chain, liq=25_000)
        assert verdict == "pass", (chain, why)
        assert info["top_wallet"] == 3.0
        assert info["top10"] == 5.0
        assert info["safety_source"] == "goplus"


def test_honeypot_tax_source_owner_whale_blocked():
    cases = [
        ({"is_honeypot": "1"}, "honeypot"),
        ({"cannot_sell_all": "1"}, "cannot sell all"),
        ({"cannot_buy": "1"}, "cannot buy"),
        ({"buy_tax": "0.11"}, "buy tax"),
        ({"sell_tax": "0.25"}, "sell tax"),
        ({"is_open_source": "0"}, "unverified"),
        ({"hidden_owner": "1"}, "hidden owner"),
        ({"can_take_back_ownership": "1"}, "take back"),
        ({"selfdestruct": "1"}, "selfdestruct"),
        ({"transfer_pausable": "1"}, "pausable"),
        ({"is_blacklisted": "1"}, "blacklist"),
    ]
    for over, needle in cases:
        verdict, why, _info = evm_safety.judge(_clean_payload(**over), BSC, "bsc", liq=40_000)
        assert verdict == "hard", (over, why)
        assert needle in why, (needle, why)
        verdict, why, _info = evm_safety.judge(_clean_payload(BASE.lower(), **over), BASE, "base", liq=40_000)
        assert verdict == "hard", (over, why)

    whale = _clean_payload()
    whale["result"][BSC]["holders"].append({
        "address": "0x4444444444444444444444444444444444444444",
        "percent": "0.08", "is_contract": 0, "is_locked": 0, "tag": "",
    })
    verdict, why, _info = evm_safety.judge(whale, BSC, "bsc", liq=40_000)
    assert verdict == "hard"
    assert "top wallet" in why

    concentrated = _clean_payload()
    concentrated["result"][BSC]["holders"] = [
        {"address": f"0x{i:040x}", "percent": "0.04", "is_contract": 0, "is_locked": 0}
        for i in range(1, 11)
    ]
    verdict, why, _info = evm_safety.judge(concentrated, BSC, "base", liq=40_000)
    assert verdict == "hard"
    assert "top 10" in why


def test_fail_closed_and_liq_floor():
    verdict, why, _info = evm_safety.judge(None, BSC, "bsc", liq=40_000)
    assert verdict == "hard" and "missing" in why
    verdict, why, _info = evm_safety.judge({"code": 0, "result": {}}, BSC, "bsc", liq=40_000)
    assert verdict == "hard"
    verdict, why, _info = evm_safety.judge(_clean_payload(), BSC, "bsc", liq=12_000)
    assert verdict == "hard" and "EVM floor" in why

    def boom(*_a, **_k):
        raise TimeoutError("slow")

    verdict, why, info = evm_safety.analyze(BSC, "bsc", boom, liq=40_000)
    assert verdict == "hard"
    assert "GoPlus" in why
    assert info == {}

    def empty(*_a, **_k):
        return None, "HTTP 500"

    verdict, why, _info = evm_safety.analyze(BSC, "base", empty, liq=40_000)
    assert verdict == "hard"
    assert "unavailable" in why

    missing_tax = _clean_payload()
    missing_tax["result"][BSC]["buy_tax"] = ""
    verdict, why, _info = evm_safety.judge(missing_tax, BSC, "bsc", liq=40_000)
    assert verdict == "hard" and "buy_tax" in why


def test_reason_gate_and_mc_cap_on_evm():
    state = {}
    narratives.ensure_state(state)
    junk = dict(
        ca=BSC, name="RandomBsc", sym="RBSC", source="fresh", lane="fresh",
        chain="bsc", b1=20, s1=10, b5=8, s5=3, socials={}, mc=40_000, liq=25_000,
        dex="pancakeswap",
    )
    ok, why, _ = narratives.verifiable_reason(junk, state)
    assert ok is False
    assert "reason" in why

    high = dict(
        junk, name="HighBsc", socials={"twitter": True, "telegram": False, "website": True},
        mc=180_000, liq=40_000,
    )
    ok, why, _ = narratives.verifiable_reason(high, state)
    assert ok is False
    assert "non-catalyst cap" in why

    tweeted = dict(
        high, source="x", lane="tweet", tweet_url="https://x.com/i/web/status/9",
        tweet_views=8000, tweet_handle="caller",
    )
    ok, why, _ = narratives.verifiable_reason(tweeted, state)
    assert ok is True

    base_high = dict(high, ca=BASE.lower(), chain="base", dex="uniswap")
    ok, why, _ = narratives.verifiable_reason(base_high, state)
    assert ok is False
    assert "non-catalyst cap" in why

    base_ok = dict(
        base_high, ca="0x1111111111111111111111111111111111111111",
        mc=80_000, liq=25_000, c1=125.0, c5=8.0, v1=50_000,
        h1=125.0, m5=8.0, vol1h=50_000, b1=180, s1=110, b5=20, s5=10,
    )
    ok, why, _ = narratives.verifiable_reason(base_ok, state)
    assert ok is True

    base_flat = dict(base_ok, c1=12.0, h1=12.0, v1=18_000, vol1h=18_000)
    ok, why, _ = narratives.verifiable_reason(base_flat, state)
    assert ok is False


def test_chain_cards_and_buttons():
    sol_metrics = dict(
        ca=SOL, name="Radar Frog", sym="RFRG", chain="solana",
        mc=83400, liq=41000, vol1h=12000, h1=18, age_min=42,
        tweet_text="Radar frog is live", why_created="Unknown",
    )
    sol_info = dict(
        holders=860, creator_pct=1.2, creator_known=True, insiders=2.4, insiders_known=True,
        top_wallet=3.1, top_wallet_known=True, top10=16.0, top10_known=True,
        bundle="top 19 holders checked, no same-balance or distributed bundle",
        lp="100% locked/burned (pumpswap)", score=8, score_known=True, dev_sold=False,
    )
    sol_card, _ = alertcard.build_card(sol_metrics, sol_info, confidence=54)
    assert "Chain: SOL" in sol_card
    assert "Coin Info" in sol_card and "Safety Check" in sol_card
    sol_kb = links.vip_keyboard(SOL, "https://dexscreener.com/solana/pair")
    labels = [b["text"] for row in sol_kb["inline_keyboard"] for b in row]
    blob = str(sol_kb)
    assert "FOMO" in labels and "Phantom" in labels and "Axiom" in labels
    assert "💊 Buy on Pump.fun" in labels
    assert "pump.fun/coin/" in blob
    assert "ref=d2op" in blob

    bsc_metrics = dict(sol_metrics, ca=BSC, chain="bsc", name="Bnb Frog", sym="BNBF")
    bsc_info = dict(sol_info, safety_source="goplus", goplus=True, insiders_known=False, bundle="GoPlus top holders checked, LP/burn/contracts ignored")
    bsc_card, _ = alertcard.build_card(bsc_metrics, bsc_info, confidence=50)
    assert "Chain: BSC" in bsc_card
    assert "GoPlus" in bsc_card
    assert "LP LP" not in bsc_card
    bsc_kb = links.vip_keyboard(BSC, f"https://dexscreener.com/bsc/{BSC}", chain="bsc")
    bsc_blob = str(bsc_kb)
    bsc_labels = [b["text"] for row in bsc_kb["inline_keyboard"] for b in row]
    assert "FOMO" in bsc_labels and "Phantom" in bsc_labels and "Axiom" in bsc_labels
    assert "PancakeSwap" in bsc_labels and "📊 Chart" in bsc_labels and "🛡️ GoPlus" in bsc_labels
    assert f"fomo.family/tokens/bnb/{BSC}" in bsc_blob
    assert "ref=d2op" in bsc_blob
    assert f"phantom.com/tokens/bnb/{BSC}" in bsc_blob
    assert f"axiom.trade/t/{BSC}?chain=bnb&ref=d2op" in bsc_blob
    assert f"pancakeswap.finance/swap?outputCurrency={BSC}&chain=bsc" in bsc_blob
    assert f"dexscreener.com/bsc/{BSC}" in bsc_blob
    assert f"gopluslabs.io/token-security/56/{BSC}" in bsc_blob
    assert "pump.fun" not in bsc_blob
    assert "phantom.com/tokens/solana" not in bsc_blob
    assert "fomo.family/tokens/solana" not in bsc_blob
    assert "phantom.com/tokens/bsc/" not in bsc_blob

    missing_lp = _clean_payload()
    missing_lp["result"][BSC]["lp_holders"] = []
    _verdict, _why, missing_info = evm_safety.judge(missing_lp, BSC, "bsc", liq=40_000)
    missing_card, _ = alertcard.build_card(bsc_metrics, missing_info, confidence=50)
    assert "LP LP" not in missing_card
    assert "LP lock not reported" in missing_card
    doubled, _ = alertcard.build_card(bsc_metrics, dict(missing_info, lp="LP lock not reported"), confidence=50)
    assert "LP LP" not in doubled
    assert "LP lock not reported" in doubled

    base_metrics = dict(sol_metrics, ca=BASE.lower(), chain="base", name="Base Frog", sym="BASEF")
    base_card, _ = alertcard.build_card(base_metrics, bsc_info, confidence=50)
    assert "Chain: BASE" in base_card
    assert "LP LP" not in base_card
    base_kb = links.vip_keyboard(BASE, f"https://dexscreener.com/base/{BASE.lower()}", chain="base")
    base_blob = str(base_kb)
    base_labels = [b["text"] for row in base_kb["inline_keyboard"] for b in row]
    assert "FOMO" in base_labels and "Phantom" in base_labels and "Axiom" in base_labels
    assert "Uniswap" in base_labels and "📊 Chart" in base_labels and "🛡️ GoPlus" in base_labels
    assert f"fomo.family/tokens/base/{BASE.lower()}" in base_blob
    assert "ref=d2op" in base_blob
    assert f"phantom.com/tokens/base/{BASE.lower()}" in base_blob
    assert f"axiom.trade/t/{BASE.lower()}?chain=base&ref=d2op" in base_blob
    assert f"app.uniswap.org/swap?outputCurrency={BASE.lower()}&chain=base" in base_blob
    assert f"dexscreener.com/base/{BASE.lower()}" in base_blob
    assert f"gopluslabs.io/token-security/8453/{BASE.lower()}" in base_blob
    assert "pump.fun" not in base_blob
    assert "phantom.com/tokens/solana" not in base_blob
    assert "fomo.family/tokens/solana" not in base_blob

    ink_metrics = dict(sol_metrics, ca=INK, chain="ink", name="Inku the Cat", sym="INKU")
    ink_info = dict(
        sol_info, safety_source="geckoterminal", geckoterminal=True, holders_reported=False,
        creator_known=False, insiders_known=False, top_wallet_known=False, top10_known=False,
        bundle="holder breakdown not reported", lp="lock not reported",
    )
    ink_card, _ = alertcard.build_card(ink_metrics, ink_info, confidence=50)
    assert "Chain: INK" in ink_card
    assert "GeckoTerminal pass" in ink_card
    assert "GoPlus pass" not in ink_card
    assert "Holder breakdown not reported" in ink_card
    ink_kb = links.vip_keyboard(INK_MIXED, f"https://dexscreener.com/ink/{INK}", chain="ink")
    ink_blob = str(ink_kb)
    ink_labels = [b["text"] for row in ink_kb["inline_keyboard"] for b in row]
    assert "FOMO" in ink_labels and "Phantom" in ink_labels and "Axiom" in ink_labels
    assert "Uniswap" in ink_labels and "📊 Chart" in ink_labels and "Explorer" in ink_labels
    assert f"fomo.family/tokens/ink/{INK}" in ink_blob
    assert "ref=d2op" in ink_blob
    assert f"phantom.com/tokens/ink/{INK}" in ink_blob
    assert f"axiom.trade/t/{INK}?chain=ink&ref=d2op" in ink_blob
    assert f"app.uniswap.org/swap?outputCurrency={INK}&chain=ink" in ink_blob
    assert f"dexscreener.com/ink/{INK}" in ink_blob
    assert f"explorer.inkonchain.com/token/{INK}" in ink_blob
    assert "pump.fun" not in ink_blob
    assert "gopluslabs.io" not in ink_blob
    assert "phantom.com/tokens/solana" not in ink_blob
    assert "fomo.family/tokens/solana" not in ink_blob
    # BSC / Base buttons stay on their own paths.
    assert "PancakeSwap" in bsc_labels and "🛡️ GoPlus" in bsc_labels
    assert "Uniswap" in base_labels and "🛡️ GoPlus" in base_labels


def _ink_payload(**over):
    attrs = {
        "address": INK,
        "name": "Inku the Cat",
        "symbol": "INKU",
        "gt_score": 82.4,
        "gt_score_details": {"pool": 80.0, "transaction": 80.0, "creation": 0.0, "info": 100.0, "holders": 0.0},
        "holders": {"count": None, "distribution_percentage": None, "last_updated": None},
        "mint_authority": None,
        "freeze_authority": None,
        "is_honeypot": "unknown",
    }
    attrs.update(over)
    return {"data": {"id": f"ink_{INK}", "type": "token", "attributes": attrs}}


def test_ink_geckoterminal_safety():
    verdict, why, info = ink_safety.judge(_ink_payload(), INK, liq=25_000, sells=12)
    assert verdict == "pass", why
    assert info["safety_source"] == "geckoterminal"
    assert info["holders_reported"] is False
    assert info["gt_score"] == 82.4

    verdict, why, _info = ink_safety.judge(_ink_payload(is_honeypot="yes"), INK, liq=40_000, sells=20)
    assert verdict == "hard" and "honeypot" in why
    verdict, why, _info = ink_safety.judge(_ink_payload(is_honeypot=True), INK, liq=40_000, sells=20)
    assert verdict == "hard" and "honeypot" in why

    verdict, why, _info = ink_safety.judge(_ink_payload(gt_score=39.9), INK, liq=40_000, sells=20)
    assert verdict == "hard" and "gt_score" in why
    missing_score = _ink_payload()
    missing_score["data"]["attributes"].pop("gt_score")
    verdict, why, _info = ink_safety.judge(missing_score, INK, liq=40_000, sells=20)
    assert verdict == "hard" and "gt_score" in why

    verdict, why, _info = ink_safety.judge(_ink_payload(), INK, liq=40_000, sells=0)
    assert verdict == "hard" and "sells" in why
    verdict, why, _info = ink_safety.judge(_ink_payload(), INK, liq=40_000, sells=9)
    assert verdict == "hard" and "sells" in why

    verdict, why, _info = ink_safety.judge(_ink_payload(), INK, liq=12_000, sells=20)
    assert verdict == "hard" and "EVM floor" in why

    concentrated = _ink_payload(holders={
        "count": 80,
        "distribution_percentage": {"top_10": "40.4", "11_30": "10.0", "rest": "49.6"},
    })
    verdict, why, _info = ink_safety.judge(concentrated, INK, liq=40_000, sells=20)
    assert verdict == "hard" and "top 10" in why

    whale = _ink_payload(holders={
        "count": 40,
        "distribution_percentage": [
            {"percent": "8.0"}, {"percent": "3.0"}, {"percent": "2.0"},
        ],
    })
    verdict, why, _info = ink_safety.judge(whale, INK, liq=40_000, sells=20)
    assert verdict == "hard" and "top wallet" in why

    seen = []

    def gecko_ok(url, timeout=12, tries=2, params=None, headers=None):
        seen.append(url)
        return _ink_payload(), None

    verdict, why, info = ink_safety.analyze(INK, gecko_ok, liq=25_000, sells=15)
    assert verdict == "pass", why
    assert seen and "geckoterminal.com" in seen[0] and "/networks/ink/tokens/" in seen[0]
    assert "gopluslabs" not in seen[0]
    assert info["safety_source"] == "geckoterminal"

    def boom(*_a, **_k):
        raise TimeoutError("slow")

    verdict, why, info = ink_safety.analyze(INK, boom, liq=40_000, sells=20)
    assert verdict == "hard"
    assert "GeckoTerminal" in why
    assert info == {}

    def empty(*_a, **_k):
        return None, "HTTP 500"

    verdict, why, _info = ink_safety.analyze(INK, empty, liq=40_000, sells=20)
    assert verdict == "hard"
    assert "unavailable" in why

    verdict, why, _info = ink_safety.judge({"data": {}}, INK, liq=40_000, sells=20)
    assert verdict == "hard" and "missing" in why

    # Scanner routes Ink to GeckoTerminal, never GoPlus.
    calls = []

    def track(url, timeout=12, tries=2, params=None, headers=None):
        calls.append(url)
        if "gopluslabs" in url:
            raise AssertionError("Ink must not call GoPlus")
        return _ink_payload(), None

    original = scanner.get_json
    scanner.get_json = track
    try:
        verdict, why, info = scanner.safety_analyze({
            "ca": INK, "chain": "ink", "liq": 25_000, "s1": 14,
        })
    finally:
        scanner.get_json = original
    assert verdict == "pass", why
    assert calls and "geckoterminal.com" in calls[0]
    assert info["safety_source"] == "geckoterminal"


def test_ink_reason_gate_and_mc_cap():
    state = {}
    narratives.ensure_state(state)
    high = dict(
        ca=INK, name="HighInk", sym="HINK", source="fresh", lane="fresh",
        chain="ink", b1=20, s1=12, b5=8, s5=3, socials={"twitter": True, "telegram": False, "website": True},
        mc=180_000, liq=40_000, dex="uniswap",
    )
    ok, why, _ = narratives.verifiable_reason(high, state)
    assert ok is False
    assert "non-catalyst cap" in why


def test_evm_prefilter_liq_floor_and_quotes():
    import time
    pair = {
        "chainId": "bsc",
        "dexId": "pancakeswap",
        "pairAddress": "0xpair",
        "baseToken": {"address": MIXED, "name": "N", "symbol": "N"},
        "quoteToken": {"address": scanner.BSC_USDT, "symbol": "USDT"},
        "priceUsd": "0.0001",
        "marketCap": 80_000,
        "liquidity": {"usd": 25_000},
        "pairCreatedAt": int(time.time() * 1000) - 30 * 60 * 1000,
        "priceChange": {"m5": 2, "h1": 10},
        "txns": {"h1": {"buys": 40, "sells": 20}, "m5": {"buys": 5, "sells": 2}},
        "volume": {"h1": 15_000},
    }
    ok, why, m = scanner.prefilter(MIXED, pair)
    assert ok, why
    assert m["ca"] == BSC
    assert m["chain"] == "bsc"
    assert m["c1"] == 10
    assert m["c5"] == 2
    assert m["v1"] == 15_000
    assert m["b1"] == 40 and m["s1"] == 20
    assert m["b5"] == 5 and m["s5"] == 2
    base_pair = dict(pair, chainId="base", dexId="uniswap",
                     quoteToken={"address": scanner.BASE_WETH, "symbol": "WETH"})
    _ok, _why, base_m = scanner.prefilter(BASE, base_pair, scanner.TWEET_LIMITS)
    assert base_m["c1"] == 10 and base_m["c5"] == 2 and base_m["v1"] == 15_000
    assert base_m["chain"] == "base"
    thin = dict(pair, liquidity={"usd": 12_000})
    ok, why, _m = scanner.prefilter(BSC, thin, scanner.TWEET_LIMITS)
    assert not ok and "EVM floor" in why
    ink_pair = dict(
        pair, chainId="ink", dexId="uniswap",
        baseToken={"address": INK_MIXED, "name": "Inku", "symbol": "INKU"},
        quoteToken={"address": scanner.INK_ETH, "symbol": "ETH"},
        liquidity={"usd": 25_000},
    )
    ok, why, ink_m = scanner.prefilter(INK_MIXED, ink_pair, scanner.TWEET_LIMITS)
    assert ok, why
    assert ink_m["ca"] == INK
    assert ink_m["chain"] == "ink"
    assert ink_m["chain_label"] == "INK"
    thin_ink = dict(ink_pair, liquidity={"usd": 12_000})
    ok, why, _m = scanner.prefilter(INK, thin_ink, scanner.TWEET_LIMITS)
    assert not ok and "EVM floor" in why
    assert scanner.DEX_CHAINS == ("solana", "bsc", "base", "ink")
    assert scanner.scan_chains() == ("solana", "bsc", "base", "ink")
    assert scanner.gecko_network("ink") == "ink"
    assert "ink" in scanner.EVM_CHAINS
    assert "ink" not in scanner.GOPLUS_CHAINS


if __name__ == "__main__":
    test_extract_evm_and_solana()
    test_clean_bsc_and_base_pass()
    test_honeypot_tax_source_owner_whale_blocked()
    test_fail_closed_and_liq_floor()
    test_reason_gate_and_mc_cap_on_evm()
    test_chain_cards_and_buttons()
    test_ink_geckoterminal_safety()
    test_ink_reason_gate_and_mc_cap()
    test_evm_prefilter_liq_floor_and_quotes()
    print("evm tests ok")

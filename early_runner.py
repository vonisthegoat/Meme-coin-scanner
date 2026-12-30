"""Early pump.fun / PumpSwap lane.

Catches coins still around $8K–$60K market cap, before a run toward $100K.
Holder safety is a hard gate. Momentum, a rising market cap, socials, and a
real bonding-curve fill are required too. At most a few posts per day.

pump.fun's old frontend host is Cloudflare-blocked from GitHub runners. The
currently-live list on frontend-api-v3 does respond. A single-coin lookup
returns 404, so fill rate is measured only when that list or a PumpSwap
graduation tells us. Missing fill is a reject, not a guess.
"""
import time

import alertcard
import curve
import decisionlog
import holders
import links
import phantom_signal
import settings

TAG = "⚡ EARLY — small size, high risk"
NO_QUALIFIED = "NO QUALIFIED OPPORTUNITIES"


def _history(state, ca):
    bucket = state.setdefault("early_seen", {})
    rows = bucket.get(ca)
    if not isinstance(rows, list):
        rows = []
        bucket[ca] = rows
    return rows


def remember(state, ca, mc, buyers, tx_count, now):
    rows = _history(state, ca)
    rows.append({"ts": now, "mc": mc, "buyers": buyers, "tx": tx_count})
    del rows[:-8]
    # Keep the book from growing without a bound.
    if len(state["early_seen"]) > 400:
        oldest = sorted(state["early_seen"].items(), key=lambda item: (item[1] or [{}])[-1].get("ts", 0))
        for key, _rows in oldest[:100]:
            state["early_seen"].pop(key, None)


def _rising(rows, need):
    if len(rows) < need:
        return False
    tail = rows[-need:]
    mcs = [row.get("mc") for row in tail]
    if any(not isinstance(mc, (int, float)) for mc in mcs):
        return False
    return all(mcs[i] > mcs[i - 1] for i in range(1, len(mcs)))


def _flag(rows, key):
    if len(rows) < 2:
        return False
    prev, last = rows[-2].get(key), rows[-1].get(key)
    if not isinstance(prev, (int, float)) or not isinstance(last, (int, float)):
        return False
    return last > prev


def day_count(state, now):
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    book = state.setdefault("early_posts", {"utc_day": day, "count": 0})
    if book.get("utc_day") != day:
        book["utc_day"] = day
        book["count"] = 0
    try:
        return int(book.get("count") or 0)
    except (TypeError, ValueError):
        return 0


def mark_posted(state, now):
    day_count(state, now)
    state["early_posts"]["count"] = int(state["early_posts"].get("count") or 0) + 1


def evaluate(metrics, history, cfg, holder_ok, holder_reason, fill, dev_sold_flag):
    """Return (ok, reasons, score). history includes the reading just stored."""
    reasons = []
    mc = metrics.get("mc")
    if not isinstance(mc, (int, float)) or isinstance(mc, bool):
        reasons.append("market cap missing")
        mc = None
    elif mc < float(cfg["mc_min"]) or (mc > float(cfg["mc_max"]) and not metrics.get("runner")):
        reasons.append("mc out of band")
    age = metrics.get("age_min")
    if not isinstance(age, (int, float)) or isinstance(age, bool):
        reasons.append("age unknown")
    elif age < float(cfg["age_min_minutes"]):
        reasons.append("younger than the minimum age")
    elif float(cfg["age_max_minutes"]) and age > float(cfg["age_max_minutes"]) and not metrics.get("runner"):
        reasons.append("older than the early window")
    b5 = metrics.get("b5") or 0
    s5 = metrics.get("s5") or 0
    ratio_ok = s5 > 0 and b5 / s5 >= float(cfg["m5_buy_sell_ratio"]) and b5 >= float(cfg["min_m5_buys"])
    buyers_up = _flag(history, "buyers")
    tx_up = _flag(history, "tx")
    burst = metrics.get("burst") is True
    if not (ratio_ok or buyers_up or tx_up or burst):
        reasons.append("no fast buy pressure")
    if not _rising(history, int(cfg["mc_rise_checks"])):
        reasons.append("mc not rising")
    if cfg.get("require_socials") and not metrics.get("has_social"):
        # A measured on-chain trade surge (DMR-style) can stand in for socials.
        # Unknown velocity (None) never does. Holder blocks still apply after this.
        if not (cfg.get("socials_or_burst") and burst) and not metrics.get("runner"):
            reasons.append("no socials")
    if fill is None:
        reasons.append("fill rate unknown")
    elif fill < float(cfg["min_fill_rate"]):
        reasons.append("fill rate too low")
    if not holder_ok:
        reasons.append(holder_reason or "holder block")
    if dev_sold_flag is True:
        reasons.append("dev sold")
    score = 0.0
    if mc:
        # Prefer the $10K–$30K pocket Devon watches, without ignoring the rest of the band.
        center = abs(mc - 15_000) / 15_000
        score += max(0.0, 1.0 - center)
    if ratio_ok and s5:
        score += min(b5 / s5, 3.0) / 3.0
    if fill:
        score += min(fill, 1.0) * 0.5
    if metrics.get("has_social"):
        score += 0.4
    if buyers_up or tx_up:
        score += 0.3
    if burst:
        score += 0.5
    return not reasons, reasons, score


def _social(pair):
    flags = phantom_signal.social_flags(pair)
    return bool(flags.get("twitter") or flags.get("telegram") or flags.get("website"))


def _fill_for(pair):
    reserves = pair.get("virtual_sol_reserves")
    if reserves is not None:
        return holders.fill_rate(reserves)
    dex = str(pair.get("dexId") or "").lower()
    if dex in ("pumpswap", "pump_fun_amm"):
        return 1.0
    return None


def _age_minutes(pair, now_ms):
    created = pair.get("pairCreatedAt") or pair.get("created_timestamp")
    if not isinstance(created, (int, float)) or isinstance(created, bool):
        return None
    # pump.fun currently-live uses ms. DexScreener pairCreatedAt is ms too.
    if created < 10_000_000_000:
        created *= 1000
    return (now_ms - created) / 60000.0


def _metrics(pair, now_ms):
    b5, s5 = phantom_signal._window(pair, "m5")
    h1 = phantom_signal._change(pair, "h1")
    m5 = phantom_signal._change(pair, "m5")
    vol1h = phantom_signal.num((pair.get("volume") or {}).get("h1"))
    return {
        "ca": phantom_signal._sol_mint(pair) or pair.get("mint"),
        "name": (pair.get("baseToken") or {}).get("name") or pair.get("name") or "?",
        "sym": (pair.get("baseToken") or {}).get("symbol") or pair.get("symbol") or "?",
        "chain": "solana",
        "mc": phantom_signal.num(pair.get("marketCap") or pair.get("usd_market_cap") or pair.get("fdv")),
        "liq": phantom_signal.num((pair.get("liquidity") or {}).get("usd") or pair.get("canonical_pool_liquidity_usd")),
        "h1": h1,
        "m5": m5,
        "c1": h1,
        "c5": m5,
        "age_min": _age_minutes(pair, now_ms),
        "b5": b5,
        "s5": s5,
        "has_social": _social(pair),
        "socials": phantom_signal.social_flags(pair),
        "b1": phantom_signal._window(pair, "h1")[0],
        "s1": phantom_signal._window(pair, "h1")[1],
        "vol1h": vol1h,
        "v1": vol1h,
        "v5": phantom_signal.num((pair.get("volume") or {}).get("m5")),
        "m15": phantom_signal._change(pair, "m15"),
        "image": str(((pair.get("info") or {}).get("imageUrl")) or pair.get("image_uri") or ""),
        "url": pair.get("url") or "",
        "lane": "early",
        "source": "early",
        "dex": pair.get("dexId") or "",
    }


def collect(cfg, deadline=None, fetcher=None):
    """Solana pairs that might still be in the early market-cap band."""
    fetch = fetcher or phantom_signal._get
    found = {}

    def room():
        return deadline is None or time.time() < deadline

    def add(pair):
        if str(pair.get("chainId") or "solana").lower() not in ("solana", ""):
            return
        mint = phantom_signal._sol_mint(pair) or (pair.get("mint") if str(pair.get("chain") or pair.get("chainId") or "solana").lower() == "solana" else None)
        if pair.get("mint") and not pair.get("chainId"):
            mint = pair.get("mint")
        if not isinstance(mint, str):
            return
        found[mint] = pair

    for query in ("pumpfun", "pumpswap"):
        if not room():
            break
        data, _err = fetch("https://api.dexscreener.com/latest/dex/search", params={"q": query}, timeout=12, tries=1)
        time.sleep(0.2)
        rows = data.get("pairs") if isinstance(data, dict) else None
        for pair in rows or []:
            dex = str(pair.get("dexId") or "").lower()
            if dex in ("pumpfun", "pumpswap"):
                add(pair)
    if room():
        time.sleep(2.2)
        data, _err = fetch(
            "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=1",
            timeout=12, tries=1, headers=phantom_signal.GECKO,
        )
        pools = data.get("data") if isinstance(data, dict) else None
        for pool in pools or []:
            if not isinstance(pool, dict):
                continue
            rel = pool.get("relationships") or {}
            dex = ((rel.get("dex") or {}).get("data") or {}).get("id") or ""
            if dex not in ("pumpswap", "pump-fun", "pumpfun"):
                continue
            base = ((rel.get("base_token") or {}).get("data") or {}).get("id") or ""
            mint = base.split("_", 1)[1] if "_" in base else ""
            attrs = pool.get("attributes") or {}
            if not mint:
                continue
            found.setdefault(mint, {
                "chainId": "solana",
                "dexId": "pumpswap" if dex == "pumpswap" else "pumpfun",
                "pairAddress": attrs.get("address"),
                "baseToken": {"address": mint, "name": attrs.get("name") or "?", "symbol": (attrs.get("name") or "?").split("/")[0].strip()},
                "quoteToken": {"address": phantom_signal.SOL_MINT},
                "marketCap": phantom_signal.num(attrs.get("market_cap_usd") or attrs.get("fdv_usd")),
                "fdv": phantom_signal.num(attrs.get("fdv_usd")),
                "liquidity": {"usd": phantom_signal.num(attrs.get("reserve_in_usd"))},
                "pairCreatedAt": _iso_ms(attrs.get("pool_created_at")),
                "url": f"https://www.geckoterminal.com/solana/pools/{attrs.get('address')}",
                "txns": _gecko_tx(attrs.get("transactions") or {}),
                "volume": {},
                "priceChange": {},
            })
    if room():
        data, _err = fetch(
            "https://frontend-api-v3.pump.fun/coins/currently-live?offset=0&limit=48&includeNsfw=false",
            timeout=12, tries=1,
        )
        coins = data if isinstance(data, list) else []
        for coin in coins:
            if not isinstance(coin, dict) or not coin.get("mint"):
                continue
            mint = coin["mint"]
            pair = found.get(mint, {"chainId": "solana", "baseToken": {"address": mint}})
            pair = dict(pair)
            pair["mint"] = mint
            pair["name"] = coin.get("name")
            pair["symbol"] = coin.get("symbol")
            pair["usd_market_cap"] = coin.get("usd_market_cap")
            pair["virtual_sol_reserves"] = coin.get("virtual_sol_reserves")
            pair["created_timestamp"] = coin.get("created_timestamp")
            pair["twitter"] = coin.get("twitter")
            pair["telegram"] = coin.get("telegram")
            pair["website"] = coin.get("website")
            pair["image_uri"] = coin.get("image_uri")
            pair["creator"] = coin.get("creator")
            if not pair.get("marketCap"):
                pair["marketCap"] = coin.get("usd_market_cap")
            pair.setdefault("dexId", "pumpfun")
            info = dict(pair.get("info") or {})
            socials = list(info.get("socials") or [])
            if coin.get("twitter"):
                socials.append({"type": "twitter", "url": coin["twitter"]})
            if coin.get("telegram"):
                socials.append({"type": "telegram", "url": coin["telegram"]})
            if coin.get("website"):
                info["websites"] = info.get("websites") or [{"url": coin["website"]}]
            info["socials"] = socials
            if coin.get("image_uri"):
                info["imageUrl"] = coin["image_uri"]
            pair["info"] = info
            found[mint] = pair
    return list(found.values())


def _iso_ms(value):
    if not isinstance(value, str):
        return None
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _gecko_tx(tx):
    out = {}
    for key in ("m5", "h1", "h6"):
        row = tx.get(key) or {}
        out[key] = {"buys": row.get("buys") or 0, "sells": row.get("sells") or 0}
    return out


def run(state, token, chat_id, dry_run, deadline=None):
    cfg = settings.section("early")
    now = time.time()
    try:
        import source_scorecard
        if source_scorecard.is_distrusted(state, "early"):
            print("early lane: source auto-distrusted", flush=True)
            decisionlog.record("early", "", "", "skip", "source auto-distrusted")
            return 0
    except Exception:
        pass
    if day_count(state, now) >= int(cfg["max_posts_per_day"]):
        print("early lane: daily cap reached", flush=True)
        decisionlog.record("early", "", "", "skip", "daily cap")
        return 0
    pairs = collect(cfg, deadline)
    pairs = enrich(pairs, state, cfg, now)
    print(f"early candidates: {len(pairs)}", flush=True)
    rpc_left = int(cfg.get("rpc_checks_per_run", 8))
    now_ms = now * 1000
    ranked = []
    posted_mints = set((state.get("alerted") or {}).keys())
    for pair in pairs:
        metrics = _metrics(pair, now_ms)
        try:
            import runner
            rok, _rwhy = runner.check(metrics, pair=pair, history=list(_history(state, metrics.get("ca"))), require_holders=False)
            metrics["runner"] = bool(rok)
        except Exception:
            metrics["runner"] = False
        ca = metrics.get("ca")
        if not ca:
            continue
        mc = metrics.get("mc")
        b5 = metrics.get("b5") or 0
        s5 = metrics.get("s5") or 0
        if isinstance(mc, (int, float)):
            remember(state, ca, mc, pair.get("unique_buyers"), b5 + s5, now)
        history = list(_history(state, ca))
        if ca in posted_mints:
            decisionlog.record("early", ca, metrics.get("sym"), "fail", "duplicate mint")
            continue
        # Holder and dev-sell checks are expensive. Only spend them on coins
        # that already pass the free momentum and age gates.
        fill = _fill_for(pair)
        pre_ok, pre_reasons, score = evaluate(metrics, history, cfg, True, "", fill, None)
        # Only "no socials" / "fill rate unknown" / "no fast buy pressure" left?
        # Read the curve from RPC for the real fill and trade velocity.
        if not pre_ok and rpc_left > 0 and set(pre_reasons) <= ON_CHAIN_FIXABLE:
            rpc_left -= 1
            fill, metrics["burst"] = on_chain(ca, pair, fill, cfg, now)
            pre_ok, pre_reasons, score = evaluate(metrics, history, cfg, True, "", fill, None)
        if not pre_ok:
            decisionlog.record("early", ca, metrics.get("sym"), "fail", "; ".join(pre_reasons), score)
            continue
        if deadline is not None and time.time() >= deadline:
            decisionlog.record("early", ca, metrics.get("sym"), "fail", "time budget", score)
            break
        holder_ok, holder_why, info = _holders(ca, metrics.get("age_min"))
        dev_flag = None
        if holder_ok:
            dev_flag = _dev_sells(pair, info)
        ok, reasons, score = evaluate(metrics, history, cfg, holder_ok, holder_why, fill, dev_flag)
        verdict = "pass" if ok else "fail"
        decisionlog.record("early", ca, metrics.get("sym"), verdict, "; ".join(reasons) or "ok", score)
        if ok:
            metrics["image"] = metrics["image"] if str(metrics.get("image") or "").startswith("https://") else ""
            ranked.append((score, metrics, info or {}, fill))
    if not ranked:
        print(f"early lane: {NO_QUALIFIED}", flush=True)
        return 0
    ranked.sort(key=lambda item: (-item[0], item[1]["ca"]))
    import narratives
    posted = 0
    for score, metrics, info, _fill in ranked:
        narratives.attach_narrative_fields(metrics, state)
        ok, why, _matched = narratives.verifiable_reason(metrics, state, info=info)
        if not ok:
            print(f"early lane: {metrics.get('sym')} skipped ({why})", flush=True)
            decisionlog.record("early", metrics.get("ca"), metrics.get("sym"), "fail", why, score)
            continue
        allow, why2 = narratives.should_alert(state, metrics.get("ca"), metrics)
        if not allow:
            print(f"early lane: {metrics.get('sym')} skipped ({why2})", flush=True)
            continue
        if metrics.get("runner"):
            metrics["lane"] = "runner"
        if not _send(state, token, chat_id, dry_run, metrics, info, cfg):
            print("early lane: not posted", flush=True)
            continue
        mark_posted(state, now)
        posted += 1
        if day_count(state, now) >= int(cfg["max_posts_per_day"]):
            break
    return posted


ON_CHAIN_FIXABLE = {"no socials", "fill rate unknown", "no fast buy pressure"}


def on_chain(ca, pair, fill, cfg, now, transport=None):
    """(fill, burst) from the pump.fun curve. Missing reads stay None (reject)."""
    state = None
    dex = str(pair.get("dexId") or "").lower()
    if fill is None or dex == "pumpfun":
        state = curve.curve_state(ca, transport)
        if fill is None:
            fill = curve.curve_fill(state)
    account = None
    if dex == "pumpfun" and not (state or {}).get("complete"):
        account = (state or {}).get("address") or holders.bonding_curve_pda(ca)
    elif dex in ("pumpswap", "pump_fun_amm"):
        account = pair.get("pairAddress")
    burst = None
    if account:
        burst = curve.is_burst(curve.tx_velocity(account, now, transport), cfg)
    return fill, burst


def _needs_dex(pair):
    tx = pair.get("txns")
    if not isinstance(tx, dict) or not tx:
        return True
    return not any(((tx.get(k) or {}).get("buys") or 0) for k in ("m5", "h1"))


def enrich(pairs, state, cfg, now, fetcher=None):
    """Fill in DexScreener txns for pump.fun-live rows and re-check recent early coins.

    pump.fun's currently-live list has no trade counts, so a coin that was
    live-streaming read as "no fast buy pressure" (DMR at $93K, 1:41 PM CT).
    Coins seen in the early band in the last watch_minutes are fetched again
    so a coin is not lost between search pages (DMR vanished 1:06-1:41 PM CT).
    """
    fetch = fetcher or phantom_signal._get
    by_mint = {}
    for pair in pairs:
        mint = phantom_signal._sol_mint(pair) or pair.get("mint")
        if isinstance(mint, str):
            by_mint[mint] = pair
    want = [m for m, p in by_mint.items() if _needs_dex(p)]
    horizon = now - 60 * float(cfg.get("watch_minutes", 90))
    mc_max = float(cfg.get("mc_max", 120000))
    for mint, rows in (state.get("early_seen") or {}).items():
        if mint in by_mint or not isinstance(rows, list) or not rows:
            continue
        last = rows[-1] if isinstance(rows[-1], dict) else {}
        mc = last.get("mc")
        if (last.get("ts") or 0) >= horizon and isinstance(mc, (int, float)) and mc <= mc_max:
            want.append(mint)
    want = want[: int(cfg.get("watch_refetch_cap", 30))]
    if not want:
        return pairs
    data, _err = fetch("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(want), timeout=12, tries=1)
    rows = data if isinstance(data, list) else []
    best = {}
    for row in rows:
        if not isinstance(row, dict) or str(row.get("chainId") or "") != "solana":
            continue
        mint = (row.get("baseToken") or {}).get("address")
        if mint not in want:
            continue
        liq = phantom_signal.num((row.get("liquidity") or {}).get("usd"), 0.0)
        cur = best.get(mint)
        if cur is None or liq > phantom_signal.num((cur.get("liquidity") or {}).get("usd"), 0.0):
            best[mint] = row
    for mint, row in best.items():
        old = by_mint.get(mint)
        if old is None:
            by_mint[mint] = row
            continue
        merged = dict(row)
        for key in ("mint", "name", "symbol", "usd_market_cap", "virtual_sol_reserves", "created_timestamp",
                    "creator", "image_uri", "twitter", "telegram", "website"):
            if old.get(key) is not None:
                merged[key] = old[key]
        info = dict(row.get("info") or {})
        old_info = old.get("info") or {}
        info["socials"] = list(info.get("socials") or []) + list(old_info.get("socials") or [])
        if old_info.get("websites") and not info.get("websites"):
            info["websites"] = old_info["websites"]
        merged["info"] = info
        by_mint[mint] = merged
    return list(by_mint.values())


def _holders(ca, age_min=None):
    import scanner
    verdict, why, info = scanner.rug_analyze(ca, age_min=age_min)
    return verdict == "pass", why, info


def _dev_sells(pair, info):
    """None when the creator's trades are not in the payload we already have."""
    creator = pair.get("creator") or (info or {}).get("creator")
    trades = pair.get("trades")
    return holders.dev_sold(trades if isinstance(trades, list) else None, creator)


def _send(state, token, chat_id, dry_run, metrics, info, cfg):
    import scanner
    import postgate
    import decisionlog
    ok, why, _pair = postgate.confirm(state, metrics, info)
    if not ok:
        print(f"early lane: {metrics.get('sym')} skipped ({why})", flush=True)
        decisionlog.record("early", metrics.get("ca"), metrics.get("sym"), "skip", why)
        if str(why).startswith("fading"):
            postgate.mark_fading(state, metrics.get("ca"), why)
        return False
    confidence = None
    if isinstance(info.get("top10"), (int, float)) and isinstance(info.get("insiders"), (int, float)):
        try:
            confidence = scanner.confidence(metrics, info)
        except Exception:
            confidence = None
    text, preview = alertcard.build_card(
        metrics, info, confidence=confidence, hold_line=cfg.get("hold_minutes"),
        lane_tag=TAG, entry_reason="Early pump.fun-style coin. Small size, high risk.",
    )
    keyboard = links.vip_keyboard(metrics["ca"], metrics.get("url"))
    print("\n----- EARLY -----\n" + text + "\n----------------\n", flush=True)
    if dry_run or not token or not chat_id:
        scanner._remember_call(state, metrics)
        return True
    ok, msg = scanner.post_telegram(
        text, token, chat_id, keyboard, metrics.get("image") or None, None, preview,
    )
    print(f"post {metrics.get('sym')}: {msg}", flush=True)
    if ok:
        scanner._remember_call(state, metrics)
    return bool(ok)

"""PHANTOM SIGNAL: the 1K-coin fallback after the tweet lane posts nothing.

Carrier Pigeon confirms buying pressure with several independent signals.
Quiet Librarian is the social path, with a lower liquidity floor.
DexScreener does not split buy and sell volume, so ratios use transaction counts.

Paper trading only. This module never builds or sends a swap.
"""
import time

import requests

import alertcard
import decisionlog
import links
import settings
import statsbook

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
QUOTES = {SOL_MINT, USDC_MINT}
UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
GECKO = {"Accept": "application/json;version=20230302", "User-Agent": UA["User-Agent"]}
NO_QUALIFIED = "NO QUALIFIED OPPORTUNITIES"
_SESSION = requests.Session()
_SESSION.headers.update(UA)


def num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _window(pair, name):
    tx = ((pair.get("txns") or {}).get(name) or {})
    return num(tx.get("buys"), 0.0), num(tx.get("sells"), 0.0)


def _change(pair, name):
    raw = (pair.get("priceChange") or {}).get(name)
    if raw is None:
        return None
    return num(raw, None)


def social_flags(pair):
    info = pair.get("info") or {}
    flags = {"twitter": False, "telegram": False, "website": bool(info.get("websites"))}
    for row in info.get("socials") or []:
        if isinstance(row, dict) and row.get("url"):
            kind = str(row.get("type") or "").lower()
            if kind in flags:
                flags[kind] = True
    if pair.get("twitter"):
        flags["twitter"] = True
    return flags


def meaningful_social(flags):
    """An X/Twitter link plus at least one other public social or a website."""
    return bool(flags.get("twitter") and (flags.get("telegram") or flags.get("website")))


def _ratio(buys, sells):
    if sells <= 0:
        return None
    return buys / sells


def signal_path(liq, flags, cfg):
    """Which floor applies. Never lowers either floor to force a pass."""
    social = meaningful_social(flags)
    dex_ok = liq >= float(cfg["liq_min_dex"])
    social_ok = social and liq >= float(cfg["liq_min_social"])
    if dex_ok and social_ok:
        return "combined"
    if social_ok:
        return "quiet_librarian"
    if dex_ok:
        return "carrier_pigeon"
    if social:
        return None  # has socials, but under the $100K floor
    return None


def _score(pair, flags, cfg, fresh_seconds):
    weights = cfg.get("weights") or {}
    liq = num((pair.get("liquidity") or {}).get("usd"), 0.0)
    mc = num(pair.get("marketCap") or pair.get("fdv"), 0.0)
    b5, s5 = _window(pair, "m5")
    b1, s1 = _window(pair, "h1")
    b6, s6 = _window(pair, "h6")
    ratios = [r for r in (_ratio(b5, s5), _ratio(b1, s1), _ratio(b6, s6)) if r is not None]
    buy_s = min(sum(ratios) / len(ratios), 3.0) / 3.0 if ratios else 0.0
    sell_pressure = s1 / max(b1 + s1, 1.0)
    vol = num((pair.get("volume") or {}).get("h1"), 0.0)
    vol6 = num((pair.get("volume") or {}).get("h6"), 0.0)
    vol_s = min(vol / 100_000.0, 1.0)
    hour_share = (vol6 / 6.0) if vol6 else 0.0
    consist = 1.0 if hour_share and 1.0 <= (vol / hour_share) <= 2.5 else 0.4
    m5 = _change(pair, "m5")
    price_s = 0.2
    if m5 is not None and 0 <= m5 <= float(cfg["spike_cap_m5"]):
        price_s = 1.0 - (m5 / max(float(cfg["spike_cap_m5"]), 1.0)) * 0.5
    social_s = 1.0 if meaningful_social(flags) else (0.4 if flags.get("twitter") else 0.0)
    liq_band = (liq / mc) if mc else 0.0
    liq_s = 1.0 if 0.08 <= liq_band <= 0.5 else 0.5
    stale = float(cfg["stale_minutes"]) * 60.0
    fresh_s = 0.0 if fresh_seconds is None else max(0.0, 1.0 - (fresh_seconds / max(stale, 1.0)))
    parts = {
        "liquidity": liq_s,
        "social": social_s,
        "buy": buy_s,
        "sell": 1.0 - sell_pressure,
        "volume": vol_s,
        "consistency": consist,
        "price": price_s,
        "fresh": fresh_s,
    }
    total = 0.0
    for key, weight in weights.items():
        total += float(weight) * parts.get(key, 0.0)
    return total


def evaluate(pair, cfg, enriched=False):
    """Judge one pair. Pending means the cheap checks passed and enrichment is still required."""
    reasons = []
    mint = ((pair.get("baseToken") or {}).get("address")) or pair.get("ca") or ""
    sym = ((pair.get("baseToken") or {}).get("symbol")) or pair.get("sym") or ""
    chain = str(pair.get("chainId") or pair.get("chain") or "").lower()
    if chain and chain != "solana":
        reasons.append("not solana")
    quote = ((pair.get("quoteToken") or {}).get("address")) or ""
    if quote and quote not in QUOTES:
        reasons.append("odd quote token")
    liq = num((pair.get("liquidity") or {}).get("usd"), None)
    mc = num(pair.get("marketCap") or pair.get("fdv"), None)
    if liq is None or mc is None or mc <= 0:
        reasons.append("incomplete market data")
        return _result(False, False, reasons, 0.0, None, mint, sym, pair, cfg)
    flags = social_flags(pair)
    path = signal_path(liq, flags, cfg)
    if path is None:
        if meaningful_social(flags):
            reasons.append(f"liq ${liq:,.0f} under social floor ${float(cfg['liq_min_social']):,.0f}")
        else:
            reasons.append(f"liq ${liq:,.0f} under dex floor ${float(cfg['liq_min_dex']):,.0f}")
    b5, s5 = _window(pair, "m5")
    b1, s1 = _window(pair, "h1")
    b6, s6 = _window(pair, "h6")
    ratio_need = float(cfg["buy_sell_ratio"])
    min_sells = float(cfg["min_sells_each_window"])
    for label, buys, sells in (("m5", b5, s5), ("h1", b1, s1), ("h6", b6, s6)):
        if sells < min_sells:
            reasons.append(f"{label} sells missing")
        elif buys / sells < ratio_need:
            reasons.append(f"{label} buys/sells {buys / sells:.2f} < {ratio_need}")
    vol1 = num((pair.get("volume") or {}).get("h1"), None)
    vol6 = num((pair.get("volume") or {}).get("h6"), None)
    if vol1 is None or vol6 is None:
        reasons.append("volume incomplete")
    elif vol1 <= (vol6 / 6.0) * float(cfg["volume_rise_ratio"]):
        reasons.append("volume not rising")
    if b1 <= 0:
        reasons.append("no h1 buys")
    elif (b5 / 5.0) <= (b1 / 60.0) * float(cfg["buy_accel_ratio"]):
        reasons.append("buy count not accelerating")
    drop = float(cfg["near_high_max_drop"])
    for label in ("m5", "h1", "h6"):
        change = _change(pair, label)
        if change is None:
            reasons.append(f"{label} price change missing")
        elif change <= -drop:
            reasons.append(f"price {change:.0f}% off the {label} window")
    m5 = _change(pair, "m5")
    if m5 is not None and m5 > float(cfg["spike_cap_m5"]):
        reasons.append(f"5m spike {m5:+.0f}%")
    m15 = pair.get("m15")
    if m15 is None:
        m15 = _change(pair, "m15")
    if m15 is not None and m15 > float(cfg["spike_cap_m15"]):
        reasons.append(f"15m spike {m15:+.0f}%")
    if s1 > 0 and (s5 / 5.0) > (s1 / 60.0) * float(cfg["sell_accel_factor"]):
        reasons.append("sells accelerating")
    if vol1 is not None and mc and vol1 > float(cfg["abnormal_vol_vs_mc"]) * mc:
        reasons.append("volume far above market cap")
    if vol1 is not None and liq and vol1 > float(cfg["abnormal_vol_vs_liq"]) * liq:
        reasons.append("volume far above liquidity")
    if vol1 is not None and liq and s1 > 0 and vol1 > float(cfg["wash_vol_vs_liq"]) * liq:
        ratio = b1 / s1
        if 0.9 <= ratio <= 1.1:
            reasons.append("wash-trading hint")
    buyers = pair.get("unique_buyers")
    if buyers is not None and b1 > 0 and (b1 / max(num(buyers, 1), 1)) > float(cfg["max_buys_per_buyer"]):
        reasons.append("too many buys per unique buyer")
    needs_enrich = pair.get("unique_buyers") is None or m15 is None or pair.get("trade_age_s") is None
    if enriched:
        if pair.get("unique_buyers") is None:
            reasons.append("unique buyers unavailable")
        elif num(pair.get("unique_buyers"), 0) < float(cfg["min_unique_buyers"]):
            reasons.append("unique buyers below minimum")
        if m15 is None:
            reasons.append("15m change unavailable")
        age = pair.get("trade_age_s")
        if age is None:
            reasons.append("missing trade timestamp")
        elif age > float(cfg["stale_minutes"]) * 60.0:
            reasons.append("stale pair data")
        pending = False
        ok = path is not None and not reasons
    else:
        pending = path is not None and not reasons and needs_enrich
        ok = path is not None and not reasons and not needs_enrich
    score = _score(pair, flags, cfg, pair.get("trade_age_s")) if path else 0.0
    return _result(ok, pending, reasons, score, path, mint, sym, pair, cfg)


def _result(ok, pending, reasons, score, path, mint, sym, pair, cfg):
    b1, s1 = _window(pair, "h1")
    return {
        "ok": ok,
        "pending": pending,
        "reasons": reasons,
        "score": score,
        "signal": path,
        "ca": mint,
        "sym": sym,
        "liq": num((pair.get("liquidity") or {}).get("usd"), 0.0),
        "buy_ratio": (b1 / s1) if s1 else 0.0,
        "pair": pair,
        "reason_line": _reason_line(path, pair),
    }


def _reason_line(path, pair):
    names = {
        "carrier_pigeon": "Carrier Pigeon",
        "quiet_librarian": "Quiet Librarian",
        "combined": "Carrier Pigeon + Quiet Librarian",
    }
    b5, s5 = _window(pair, "m5")
    b1, s1 = _window(pair, "h1")
    who = names.get(path, "signals")
    return f"{who}: txn buys lead on m5 ({b5:.0f}/{s5:.0f}) and h1 ({b1:.0f}/{s1:.0f}). DexScreener has no buy/sell USD split."


def rank_key(row):
    """Strongest score first. Ties use buy ratio, then liquidity, then mint. Never API order."""
    return (-row["score"], -row["buy_ratio"], -row["liq"], row["ca"])


def choose(pairs, cfg, holder_fn=None, enriched=True, seen=None):
    """Rank pairs that pass. holder_fn(ca) -> (ok, reason, info)."""
    seen = seen or set()
    decisions = []
    qualified = []
    for pair in pairs or []:
        if not isinstance(pair, dict):
            continue
        row = evaluate(pair, cfg, enriched=enriched)
        if row["ca"] and row["ca"] in seen:
            row["ok"] = False
            row["pending"] = False
            row["reasons"] = ["duplicate mint"]
        verdict = "pass" if row["ok"] else ("pending" if row["pending"] else "fail")
        reason = "ok" if row["ok"] else "; ".join(row["reasons"]) or "fail"
        decisions.append(dict(row, verdict=verdict, reason=reason))
        decisionlog.record("phantom", row["ca"], row["sym"], verdict, reason, row["score"])
        if row["ok"]:
            qualified.append(row)
    qualified.sort(key=rank_key)
    if holder_fn is None:
        return (qualified[0] if qualified else None), decisions
    cleared = []
    for row in qualified:
        ok, why, info = holder_fn(row["ca"])
        if ok:
            row["info"] = info or {}
            decisionlog.record("phantom", row["ca"], row["sym"], "pass", "holder block clear", row["score"])
            cleared.append(row)
            continue
        decisionlog.record("phantom", row["ca"], row["sym"], "fail", why or "holder block", row["score"])
    return cleared, decisions


def entry_signals_ok(pair, cfg):
    """Pressure rules DexScreener can answer without a second API.

    Missing unique-buyer or 15m fields do not count as an exit. A failed ratio,
    a spike, or a volume fade does.
    """
    row = evaluate(pair, cfg, enriched=False)
    killers = ("buys/sells", "not accelerating", "not rising", "spike", "sells accelerating", "off the")
    return not any(any(word in reason for word in killers) for reason in row["reasons"])


def open_paper(paper, row, cfg, now):
    """One position. Full size. No second entry in the same mint."""
    if not isinstance(paper, dict):
        return False, "no paper book"
    if paper.get("open"):
        return False, "position already open"
    ca = row["ca"]
    for past in paper.get("closed") or []:
        if isinstance(past, dict) and past.get("ca") == ca:
            return False, "duplicate mint"
    price = num((row["pair"].get("priceUsd")))
    if not price or price <= 0:
        return False, "no entry price"
    vol = num(((row["pair"].get("volume") or {}).get("h1")))
    paper["open"] = {
        "label": "PAPER",
        "ca": ca,
        "sym": row.get("sym"),
        "signal": row.get("signal"),
        "entry_price": price,
        "entry_mc": num(row["pair"].get("marketCap")),
        "size_usd": float(cfg["size_usd"]),
        "ts": now,
        "entry_reason": row.get("reason_line"),
        "last_vol_h1": vol,
    }
    return True, "opened PAPER"


def mark_paper(paper, quote, cfg, now):
    """Full exit on stop, seller takeover, invalid signals, or the round timer.

    A price gain does not close the position. There is no take-profit and no partial sell.
    """
    pos = (paper or {}).get("open")
    if not isinstance(pos, dict):
        return "flat", ""
    price = num((quote or {}).get("price"))
    entry = num(pos.get("entry_price"))
    if not price or not entry or price <= 0 or entry <= 0:
        return "hold", "no price"
    change = price / entry - 1.0
    stop = float(cfg["stop_loss_pct"]) / 100.0
    reason = None
    if change <= -stop:
        reason = "stop"
    elif now - float(pos.get("ts") or now) >= float(cfg["round_hours"]) * 3600.0:
        reason = "round end"
    else:
        b5 = num(quote.get("b5"), 0.0)
        s5 = num(quote.get("s5"), 0.0)
        b1 = num(quote.get("b1"), 0.0)
        s1 = num(quote.get("s1"), 0.0)
        vol = num(quote.get("vol_h1"))
        prev = num(pos.get("last_vol_h1"))
        falling = prev is not None and vol is not None and vol < prev
        if vol is not None:
            pos["last_vol_h1"] = vol
        if s5 > b5 and s1 > b1 and falling:
            reason = "seller takeover"
        elif quote.get("signals_ok") is False:
            reason = "entry signals invalidated"
    if reason is None:
        return "hold", "open"
    _close_paper(paper, price, reason, now, cfg)
    return "close", reason


def _close_paper(paper, price, reason, now, cfg):
    pos = paper.get("open") or {}
    paper["open"] = None
    entry = float(pos.get("entry_price") or 0) or 1.0
    size = float(pos.get("size_usd") or cfg.get("size_usd") or 0)
    ret = (price / entry - 1.0) * 100.0
    pnl = size * (price / entry - 1.0)
    equity = float(paper.get("equity") or 0.0) + pnl
    paper["equity"] = equity
    peak = max(float(paper.get("peak_equity") or 0.0), equity)
    paper["peak_equity"] = peak
    dd = ((peak - equity) / size * 100.0) if size else 0.0
    paper["max_drawdown_pct"] = max(float(paper.get("max_drawdown_pct") or 0.0), dd)
    paper.setdefault("closed", []).append({
        "label": "PAPER",
        "status": "closed",
        "ca": pos.get("ca"),
        "sym": pos.get("sym"),
        "signal": pos.get("signal"),
        "return_pct": round(ret, 2),
        "pnl_usd": round(pnl, 4),
        "exit_reason": reason,
        "entry_reason": pos.get("entry_reason"),
        "ts": pos.get("ts"),
        "closed_ts": now,
    })
    paper["closed"] = paper["closed"][-100:]


def _paper_book(state):
    paper = state.setdefault("paper", {})
    paper.setdefault("open", None)
    paper.setdefault("closed", [])
    paper.setdefault("rejected", 0)
    paper.setdefault("equity", 0.0)
    paper.setdefault("peak_equity", 0.0)
    paper.setdefault("max_drawdown_pct", 0.0)
    return paper


def _get(url, params=None, timeout=12, tries=2, headers=None):
    err = "fail"
    for attempt in range(tries):
        try:
            response = _SESSION.get(url, params=params, timeout=timeout, headers=headers)
            if response.status_code == 200:
                return response.json(), None
            err = f"HTTP {response.status_code}"
            if response.status_code not in (429, 500, 502, 503, 504):
                break
        except (requests.RequestException, ValueError) as exc:
            err = type(exc).__name__
        if attempt + 1 < tries:
            time.sleep(0.4)
    return None, err


def _sol_mint(pair):
    if not isinstance(pair, dict):
        return None
    if str(pair.get("chainId") or "").lower() != "solana":
        return None
    mint = ((pair.get("baseToken") or {}).get("address"))
    if not isinstance(mint, str) or not (32 <= len(mint) <= 44):
        return None
    return mint


def collect(cfg, deadline=None, fetcher=None):
    """Unique Solana mints from the free lists. Returns (pairs, unique_count, errors)."""
    fetch = fetcher or _get
    cap = max(1, int(cfg.get("candidate_cap") or 1000))
    found = {}
    errors = []

    def room():
        return deadline is None or time.time() < deadline

    def add_pair(pair):
        mint = _sol_mint(pair)
        if not mint or (mint not in found and len(found) >= cap):
            return
        if found.get(mint) is None:
            found[mint] = pair

    def add_mint(mint, chain):
        if chain and str(chain).lower() != "solana":
            return
        if not isinstance(mint, str) or len(found) >= cap:
            return
        found.setdefault(mint, None)

    lists = (
        "https://api.dexscreener.com/token-profiles/latest/v1",
        "https://api.dexscreener.com/token-boosts/top/v1",
    )
    for url in lists:
        if not room() or len(found) >= cap:
            break
        data, err = fetch(url, timeout=8, tries=2)
        if not isinstance(data, list):
            errors.append(f"{url} {err}")
            continue
        for row in data:
            if isinstance(row, dict):
                add_mint(row.get("tokenAddress"), row.get("chainId"))
    for query in cfg.get("search_queries") or []:
        if not room() or len(found) >= cap:
            break
        data, err = fetch("https://api.dexscreener.com/latest/dex/search", params={"q": query}, timeout=12, tries=2)
        time.sleep(0.2)
        if not isinstance(data, dict):
            errors.append(f"search {query} {err}")
            continue
        for pair in data.get("pairs") or []:
            add_pair(pair)
            if len(found) >= cap:
                break
    pages = (
        ("trending", "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page={page}"),
        ("new", "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page={page}"),
    )
    for label, template in pages:
        limit_pages = 2 if label == "trending" else 4
        for page in range(1, limit_pages + 1):
            if not room() or len(found) >= cap:
                break
            if page > 1 or label == "new":
                time.sleep(2.2)
            data, err = fetch(template.format(page=page), timeout=12, tries=1, headers=GECKO)
            rows = data.get("data") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                # Free GeckoTerminal often answers 429. One wait, then that list stops.
                time.sleep(8)
                data, err = fetch(template.format(page=page), timeout=12, tries=1, headers=GECKO)
                rows = data.get("data") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                errors.append(f"gecko {label} {err}")
                break
            for pool in rows:
                if not isinstance(pool, dict):
                    continue
                base = (((pool.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id") or ""
                mint = base.split("_", 1)[1] if "_" in base else ""
                add_mint(mint, "solana")
            if len(rows) < 20:
                break
    missing = [mint for mint, pair in found.items() if pair is None]
    for index in range(0, len(missing), 30):
        if not room():
            break
        chunk = missing[index:index + 30]
        data, err = fetch("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(chunk), timeout=12, tries=2)
        time.sleep(0.2)
        if not isinstance(data, list):
            errors.append(f"batch {err}")
            continue
        best = {}
        for pair in data:
            mint = _sol_mint(pair)
            if not mint:
                continue
            liq = num((pair.get("liquidity") or {}).get("usd"), 0.0)
            if mint not in best or liq > best[mint][0]:
                best[mint] = (liq, pair)
        for mint, (_liq, pair) in best.items():
            found[mint] = pair
    pairs = [pair for pair in found.values() if isinstance(pair, dict)]
    for mint, pair in found.items():
        if pair is None:
            decisionlog.record("phantom", mint, "", "fail", "no pair data")
    return pairs, len(found), errors


def _enrich(pair, fetch, now):
    """Fill 15m change, unique buyers, and the newest trade age. Failures stay missing."""
    pool = pair.get("pairAddress")
    if not pool:
        return pair
    data, _err = fetch(
        f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}",
        timeout=12, tries=1, headers=GECKO,
    )
    attrs = {}
    if isinstance(data, dict):
        raw = data.get("data")
        if isinstance(raw, dict):
            attrs = raw.get("attributes") or {}
        elif isinstance(raw, list) and raw and isinstance(raw[0], dict):
            attrs = raw[0].get("attributes") or {}
    changes = attrs.get("price_change_percentage") or {}
    if changes.get("m15") is not None:
        pair["m15"] = num(changes.get("m15"))
    buyers = ((attrs.get("transactions") or {}).get("h1") or {}).get("buyers")
    if buyers is not None:
        pair["unique_buyers"] = num(buyers)
    trades, _err = fetch(
        f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/trades",
        timeout=12, tries=1, headers=GECKO,
    )
    newest = None
    rows = trades.get("data") if isinstance(trades, dict) else None
    for trade in rows or []:
        if not isinstance(trade, dict):
            continue
        stamp = (trade.get("attributes") or {}).get("block_timestamp")
        if isinstance(stamp, str):
            newest = stamp
            break
    if newest:
        try:
            from datetime import datetime
            dt = datetime.fromisoformat(newest.replace("Z", "+00:00"))
            pair["trade_age_s"] = max(0.0, now - dt.timestamp())
        except ValueError:
            pass
    return pair


def _metrics_from_pair(pair, row, info):
    b5, s5 = _window(pair, "m5")
    b1, s1 = _window(pair, "h1")
    created = pair.get("pairCreatedAt")
    age = (time.time() * 1000 - created) / 60000 if created else None
    image = str(((pair.get("info") or {}).get("imageUrl")) or "")
    h1 = _change(pair, "h1")
    m5 = _change(pair, "m5")
    vol1h = num((pair.get("volume") or {}).get("h1"))
    return {
        "ca": row["ca"],
        "name": (pair.get("baseToken") or {}).get("name") or "?",
        "sym": row["sym"],
        "chain": "solana",
        "mc": num(pair.get("marketCap") or pair.get("fdv")),
        "liq": num((pair.get("liquidity") or {}).get("usd")),
        "h1": h1,
        "m5": m5,
        "c1": h1,
        "c5": m5,
        "age_min": age,
        "b1": b1, "s1": s1, "b5": b5, "s5": s5,
        "vol1h": vol1h,
        "v1": vol1h,
        "v5": num((pair.get("volume") or {}).get("m5")),
        "socials": social_flags(pair),
        "has_social": bool(social_flags(pair).get("twitter") or social_flags(pair).get("telegram") or social_flags(pair).get("website")),
        "image": image if image.startswith("https://") else "",
        "url": pair.get("url") or "",
        "lane": "phantom",
        "source": "phantom",
        "price": num(pair.get("priceUsd")),
    }


def _mark_open_position(state, paper, cfg, fetch, now):
    pos = paper.get("open")
    if not isinstance(pos, dict) or not pos.get("ca"):
        return
    data, _err = fetch("https://api.dexscreener.com/tokens/v1/solana/" + pos["ca"], timeout=12, tries=1)
    pair = None
    if isinstance(data, list):
        for item in data:
            if _sol_mint(item) == pos["ca"]:
                pair = item
                break
    if not pair:
        return
    b5, s5 = _window(pair, "m5")
    b1, s1 = _window(pair, "h1")
    quote = {
        "price": num(pair.get("priceUsd")),
        "b5": b5, "s5": s5, "b1": b1, "s1": s1,
        "vol_h1": num((pair.get("volume") or {}).get("h1")),
        "signals_ok": entry_signals_ok(pair, cfg),
    }
    action, why = mark_paper(paper, quote, settings.section("paper"), now)
    if action == "close":
        print(f"PAPER exit {pos.get('sym')}: {why}", flush=True)


def run(state, token, chat_id, dry_run, search=True, deadline=None):
    """Update the paper position. Search only when `search` is true. Returns posts (0 or 1)."""
    cfg = settings.section("phantom")
    paper_cfg = settings.section("paper")
    try:
        import source_scorecard
        if source_scorecard.is_distrusted(state, "phantom"):
            print("phantom lane: source auto-distrusted", flush=True)
            return 0
    except Exception:
        pass
    if paper_cfg.get("live_execution"):
        print("PAPER refused: live_execution is set; this lane does not trade", flush=True)
        return 0
    paper = _paper_book(state)
    now = time.time()
    _mark_open_position(state, paper, cfg, _get, now)
    if not search:
        return 0
    pairs, count, errors = collect(cfg, deadline, _get)
    print(f"phantom candidates: {count} unique mints", flush=True)
    for err in errors:
        print("phantom source:", err, flush=True)
    seen = set()
    for bucket in (state.get("alerted"),):
        if isinstance(bucket, dict):
            seen.update(bucket.keys())
    if isinstance(paper.get("open"), dict) and paper["open"].get("ca"):
        seen.add(paper["open"]["ca"])
    for past in paper.get("closed") or []:
        if isinstance(past, dict) and past.get("ca"):
            seen.add(past["ca"])
    survivors = []
    for pair in pairs:
        row = evaluate(pair, cfg, enriched=False)
        if row["ca"] in seen:
            decisionlog.record("phantom", row["ca"], row["sym"], "fail", "duplicate mint", row["score"])
            continue
        if row["ok"] or row["pending"]:
            verdict = "pending" if row["pending"] else "pass"
            decisionlog.record("phantom", row["ca"], row["sym"], verdict, "cheap checks passed", row["score"])
        else:
            decisionlog.record(
                "phantom", row["ca"], row["sym"], "fail",
                "; ".join(row["reasons"]) or "fail", row["score"],
            )
        if row["pending"]:
            survivors.append(row)
    survivors.sort(key=rank_key)
    shortlist = survivors[: max(1, int(cfg.get("enrich_finalists") or 8))]
    enriched_pairs = []
    for row in shortlist:
        if deadline is not None and time.time() >= deadline:
            break
        enriched_pairs.append(_enrich(dict(row["pair"]), _get, now))
        time.sleep(0.3)
    ages = {}
    for pair in enriched_pairs:
        created = pair.get("pairCreatedAt")
        mint = _sol_mint(pair)
        if mint and isinstance(created, (int, float)) and not isinstance(created, bool):
            ages[mint] = (time.time() * 1000 - created) / 60000
    picked_rows, _final = choose(enriched_pairs, cfg, holder_fn=_holder(deadline, ages), enriched=True, seen=seen)
    if not picked_rows:
        print(NO_QUALIFIED, flush=True)
        decisionlog.record("phantom", "", "", "none", NO_QUALIFIED)
        paper["rejected"] = int(paper.get("rejected") or 0) + 1
        return 0
    posted = 0
    import narratives
    for picked in picked_rows:
        metrics = _metrics_from_pair(picked["pair"], picked, picked.get("info") or {})
        flags = social_flags(picked["pair"])
        metrics["socials"] = flags
        metrics["has_social"] = bool(flags.get("twitter") or flags.get("telegram") or flags.get("website"))
        narratives.attach_narrative_fields(metrics, state, picked.get("pair"))
        ok, why, _matched = narratives.verifiable_reason(metrics, state, pair=picked.get("pair"), info=picked.get("info"))
        if not ok:
            print(f"PHANTOM SIGNAL skipped {metrics.get('sym')}: {why}", flush=True)
            decisionlog.record("phantom", picked["ca"], picked["sym"], "fail", why, picked.get("score"))
            continue
        allow, why2 = narratives.should_alert(state, metrics.get("ca"), metrics)
        if not allow:
            print(f"PHANTOM SIGNAL skipped {metrics.get('sym')}: {why2}", flush=True)
            continue
        if not _send(state, token, chat_id, dry_run, metrics, picked):
            print("PHANTOM SIGNAL not posted", flush=True)
            continue
        posted += 1
        if not paper.get("open"):
            opened, why = open_paper(paper, picked, paper_cfg, now)
            if not opened:
                print("PAPER entry skipped:", why, flush=True)
            else:
                print(f"PAPER entry {metrics['sym']} ${paper_cfg.get('size_usd')} {picked.get('signal')}", flush=True)
    return posted


def _holder(deadline, ages=None):
    ages = ages or {}
    def check(ca):
        if deadline is not None and time.time() >= deadline:
            return False, "time budget", {}
        import scanner
        verdict, why, info = scanner.rug_analyze(ca, age_min=ages.get(ca))
        return verdict == "pass", why, info
    return check


def _send(state, token, chat_id, dry_run, metrics, picked):
    import scanner
    import postgate
    import decisionlog
    info = picked.get("info") or {}
    ok, why, _pair = postgate.confirm(state, metrics, info, pair=picked.get("pair"))
    if not ok:
        print(f"PHANTOM SIGNAL skipped {metrics.get('sym')}: {why}", flush=True)
        decisionlog.record("phantom", metrics.get("ca"), metrics.get("sym"), "skip", why)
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
        metrics, info, confidence=confidence,
        lane_tag="🧠 PHANTOM SIGNAL", entry_reason=picked.get("reason_line") or "",
    )
    keyboard = links.vip_keyboard(metrics["ca"], metrics.get("url"))
    print("\n----- PHANTOM SIGNAL -----\n" + text + "\n------------------------\n", flush=True)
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

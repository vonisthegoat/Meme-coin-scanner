"""Free extra candidate sources: pump graduating, fresh migrations, Gecko trending.

Outages are skipped quietly. Every candidate still faces safety, run-start,
and the last-second momentum gate.
"""
from __future__ import annotations

import time

import curve
import decisionlog
import source_scorecard

PUMP_FILL_MIN = 0.85
PUMP_FILL_MAX = 0.99
PUMP_MIN_BUYS = 8
MIGRATION_MAX_AGE_MIN = 15.0
MIGRATION_BUY_SELL = 1.5
CANDIDATE_CAP = 12
SAFETY_CAP = 4
CURVE_READ_CAP = 12
INITIAL_VIRTUAL_SOL = 30_000_000_000
GRADUATION_SOL = 85_000_000_000
GECKO_HEADERS = {"Accept": "application/json;version=20230302"}


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _progress_from_virtual(virtual_sol):
    virtual_sol = _num(virtual_sol)
    if virtual_sol is None or virtual_sol <= 0:
        return None
    span = float(GRADUATION_SOL - INITIAL_VIRTUAL_SOL)
    if span <= 0:
        return None
    return max(0.0, min(1.0, (virtual_sol - INITIAL_VIRTUAL_SOL) / span))


def graduating_fill(coin=None, state=None):
    """Bonding-curve fill from 0 to 1. None when reserves are unknown."""
    if isinstance(state, dict):
        if state.get("complete"):
            return 1.0
        real = _num(state.get("real_sol_reserves"))
        if real is not None and real >= 0:
            return max(0.0, min(1.0, real / float(GRADUATION_SOL)))
        return _progress_from_virtual(state.get("virtual_sol_reserves"))
    if isinstance(coin, dict):
        if coin.get("complete"):
            return 1.0
        return _progress_from_virtual(coin.get("virtual_sol_reserves"))
    return None


def _best_pair(scanner, ca):
    data, _err = scanner.get_json(f"https://api.dexscreener.com/tokens/v1/solana/{ca}")
    best = None
    best_liq = -1
    for pair in data or []:
        if not isinstance(pair, dict) or str(pair.get("chainId") or "").lower() != "solana":
            continue
        liq = _num(((pair.get("liquidity") or {}).get("usd"))) or 0
        if best is None or liq > best_liq:
            best, best_liq = pair, liq
    return best


def _consider(state, scanner, token, chat_id, source, ca, pair, stats, safety_used):
    if not ca or not pair:
        stats["failed"] += 1
        return safety_used
    if ca in (state.get("alerted") or {}):
        stats["skipped"] += 1
        decisionlog.record(source, ca, "", "skip", "already called")
        return safety_used
    import brag_block
    if brag_block.blocked(state, ca):
        stats["skipped"] += 1
        decisionlog.record(source, ca, "", "skip", "bragged_cas")
        return safety_used
    if source_scorecard.is_distrusted(state, source):
        stats["skipped"] += 1
        return safety_used
    ok, why, metrics = scanner.prefilter(ca, pair)
    metrics["source"] = source
    metrics["lane"] = source
    metrics["lane_tag"] = "Source: " + source
    if not ok:
        # Runners and bigger coins may fail the early prefilter. Retry with open limits
        # only when the run-start check itself passes.
        import runstart
        rok, _rwhy = runstart.check(metrics, pair, state)
        if not rok:
            stats["failed"] += 1
            decisionlog.record(source, ca, metrics.get("sym"), "fail", why)
            return safety_used
        import big_runner
        ok, why, metrics = scanner.prefilter(ca, pair, big_runner.limits(metrics.get("mc")))
        metrics["source"] = source
        metrics["lane"] = "big_runner" if (metrics.get("mc") or 0) > 60_000 else source
        metrics["lane_tag"] = "Source: " + source
        if not ok:
            stats["failed"] += 1
            decisionlog.record(source, ca, metrics.get("sym"), "fail", why)
            return safety_used
    if safety_used >= SAFETY_CAP:
        stats["skipped"] += 1
        return safety_used
    safety_used += 1
    verdict, safe_why, info = scanner.safety_analyze(metrics)
    if verdict != "pass":
        stats["failed"] += 1
        decisionlog.record(source, ca, metrics.get("sym"), "fail", safe_why)
        return safety_used
    stats["passed"] += 1
    decisionlog.record(source, ca, metrics.get("sym"), "pass", "ok")
    source_scorecard.record_mention(state, {
        "source": source,
        "post_id": source,
        "ca": ca,
        "ticker": metrics.get("sym") or "",
        "name": metrics.get("name") or "",
        "mc_at_post": metrics.get("mc"),
        "posted": False,
        "post_type": "fresh",
    })
    if scanner.deliver_alert(state, token, chat_id, metrics, info):
        stats["posted"] += 1
        for row in (state.get("source_scorecard") or {}).get("mentions") or []:
            if isinstance(row, dict) and row.get("ca") == ca and row.get("source") == source:
                row["posted"] = True
    return safety_used


def _pump_mints(scanner, deadline=None):
    """Collect possible graduating mints from free public lists."""
    found = []
    seen = set()

    def add(mint, coin=None):
        mint = scanner.normalize_ca(mint) if mint else ""
        if not mint or mint in seen:
            return
        seen.add(mint)
        found.append((mint, coin if isinstance(coin, dict) else None))

    # DexScreener pump.fun pairs first: those are the coins most likely near graduation.
    if deadline is None or time.time() < deadline:
        try:
            data, _err = scanner.get_json(
                "https://api.dexscreener.com/latest/dex/search",
                params={"q": "pumpfun"},
                tries=1,
                timeout=8,
            )
            pairs = data.get("pairs") if isinstance(data, dict) else None
            for pair in pairs or []:
                if str(pair.get("chainId") or "").lower() != "solana":
                    continue
                if str(pair.get("dexId") or "").lower() not in ("pumpfun", "pump"):
                    continue
                add((pair.get("baseToken") or {}).get("address"))
        except Exception as exc:
            scanner.log("pump_graduating search skipped:", type(exc).__name__)
    try:
        data, err = scanner.get_json(
            "https://frontend-api-v3.pump.fun/coins/currently-live?offset=0&limit=48&includeNsfw=false",
            tries=1, timeout=8,
        )
        coins = data if isinstance(data, list) else []
        if not coins:
            scanner.log("pump_graduating live list skipped:", err or "empty")
        for coin in coins:
            if isinstance(coin, dict) and not coin.get("complete"):
                add(coin.get("mint"), coin)
    except Exception as exc:
        scanner.log("pump_graduating live list skipped:", type(exc).__name__)
    return found


def run_pump_graduating(state, scanner, token, chat_id, dry_run, deadline=None):
    source = "pump_graduating"
    stats = {"candidates": 0, "passed": 0, "posted": 0, "failed": 0, "skipped": 0}
    mints = _pump_mints(scanner, deadline)
    if not mints:
        scanner.log("pump_graduating: candidates 0, passed 0, posted 0")
        return stats
    safety_used = 0
    curve_reads = 0
    for ca, coin in mints:
        if deadline is not None and time.time() >= deadline:
            break
        if stats["candidates"] >= CANDIDATE_CAP:
            break
        fill = graduating_fill(coin=coin)
        if fill is None and curve_reads < CURVE_READ_CAP:
            curve_reads += 1
            try:
                fill = graduating_fill(state=curve.curve_state(ca))
            except Exception:
                fill = None
        if fill is None or fill < PUMP_FILL_MIN or fill > PUMP_FILL_MAX:
            continue
        pair = _best_pair(scanner, ca)
        if not pair:
            continue
        b5 = _num((((pair.get("txns") or {}).get("m5") or {}).get("buys"))) or 0
        s5 = _num((((pair.get("txns") or {}).get("m5") or {}).get("sells"))) or 0
        if b5 < PUMP_MIN_BUYS or b5 <= s5:
            continue
        stats["candidates"] += 1
        safety_used = _consider(state, scanner, token, chat_id, source, ca, pair, stats, safety_used)
    scanner.log(f"pump_graduating: candidates {stats['candidates']}, passed {stats['passed']}, posted {stats['posted']}")
    return stats


def run_fresh_migration(state, scanner, token, chat_id, dry_run, deadline=None):
    source = "fresh_migration"
    stats = {"candidates": 0, "passed": 0, "posted": 0, "failed": 0, "skipped": 0}
    try:
        data, err = scanner.get_json(
            "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=1",
            tries=1, timeout=8, headers=GECKO_HEADERS,
        )
    except Exception as exc:
        scanner.log("fresh_migration skipped:", type(exc).__name__)
        return stats
    pools = data.get("data") if isinstance(data, dict) else None
    safety_used = 0
    if not pools:
        scanner.log("fresh_migration gecko skipped:", err or "empty")
        try:
            search, _serr = scanner.get_json(
                "https://api.dexscreener.com/latest/dex/search",
                params={"q": "pumpswap"},
                tries=1,
                timeout=8,
            )
            for pair in (search.get("pairs") if isinstance(search, dict) else None) or []:
                if str(pair.get("chainId") or "").lower() != "solana":
                    continue
                dex = str(pair.get("dexId") or "").lower()
                if dex not in ("pumpswap", "raydium"):
                    continue
                created = pair.get("pairCreatedAt")
                if not isinstance(created, (int, float)):
                    continue
                created_s = created / 1000.0 if created > 10_000_000_000 else float(created)
                if (time.time() - created_s) / 60.0 > MIGRATION_MAX_AGE_MIN:
                    continue
                ca = scanner.normalize_ca((pair.get("baseToken") or {}).get("address"))
                if not ca:
                    continue
                tx = ((pair.get("txns") or {}).get("m5") or {})
                b5 = _num(tx.get("buys")) or 0
                s5 = _num(tx.get("sells")) or 0
                if s5 <= 0 or b5 < s5 * MIGRATION_BUY_SELL:
                    continue
                stats["candidates"] += 1
                safety_used = _consider(state, scanner, token, chat_id, source, ca, pair, stats, safety_used)
                if stats["candidates"] >= CANDIDATE_CAP:
                    break
        except Exception as exc:
            scanner.log("fresh_migration search skipped:", type(exc).__name__)
        scanner.log(f"fresh_migration: candidates {stats['candidates']}, passed {stats['passed']}, posted {stats['posted']}")
        return stats
    now = time.time()
    for pool in pools:
        if deadline is not None and time.time() >= deadline:
            break
        if stats["candidates"] >= CANDIDATE_CAP:
            break
        attrs = (pool or {}).get("attributes") or {}
        rel = (pool or {}).get("relationships") or {}
        dex = (((rel.get("dex") or {}).get("data") or {}).get("id") or "").lower()
        if dex not in ("pumpswap", "raydium", "pump-fun", "pumpfun"):
            continue
        base = (((rel.get("base_token") or {}).get("data") or {}).get("id") or "")
        mint = base.split("_", 1)[1] if "_" in base else ""
        created = attrs.get("pool_created_at")
        age_min = None
        if isinstance(created, str):
            try:
                from datetime import datetime
                age_min = (now - datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()) / 60.0
            except ValueError:
                age_min = None
        if age_min is None or age_min > MIGRATION_MAX_AGE_MIN:
            continue
        ca = scanner.normalize_ca(mint)
        if not ca or not (ca.endswith("pump") or dex in ("pumpswap", "pump-fun", "pumpfun")):
            continue
        pair = _best_pair(scanner, ca)
        if not pair:
            continue
        tx = ((pair.get("txns") or {}).get("m5") or {})
        b5 = _num(tx.get("buys")) or 0
        s5 = _num(tx.get("sells")) or 0
        vol = pair.get("volume") or {}
        v5 = _num(vol.get("m5")) or 0
        v1 = _num(vol.get("h1")) or 0
        if s5 <= 0 or b5 < s5 * MIGRATION_BUY_SELL:
            continue
        if v1 > 0 and v5 * 12 < v1:
            continue
        stats["candidates"] += 1
        safety_used = _consider(state, scanner, token, chat_id, source, ca, pair, stats, safety_used)
    scanner.log(f"fresh_migration: candidates {stats['candidates']}, passed {stats['passed']}, posted {stats['posted']}")
    return stats


def run_gecko_trending(state, scanner, token, chat_id, dry_run, deadline=None):
    source = "gecko_trending"
    stats = {"candidates": 0, "passed": 0, "posted": 0, "failed": 0, "skipped": 0}
    mints = []
    for path in ("trending_pools", "new_pools"):
        if deadline is not None and time.time() >= deadline:
            break
        try:
            data, err = scanner.get_json(
                f"https://api.geckoterminal.com/api/v2/networks/solana/{path}?page=1",
                tries=1, timeout=8, headers=GECKO_HEADERS,
            )
        except Exception as exc:
            scanner.log("gecko_trending skipped:", type(exc).__name__)
            continue
        pools = data.get("data") if isinstance(data, dict) else None
        if not pools:
            scanner.log("gecko_trending skipped:", path, err or "empty")
            continue
        for pool in pools:
            rel = (pool or {}).get("relationships") or {}
            base = (((rel.get("base_token") or {}).get("data") or {}).get("id") or "")
            mint = base.split("_", 1)[1] if "_" in base else ""
            ca = scanner.normalize_ca(mint)
            if ca and ca not in mints:
                mints.append(ca)
        time.sleep(0.4)
    safety_used = 0
    for ca in mints[:CANDIDATE_CAP]:
        if deadline is not None and time.time() >= deadline:
            break
        pair = _best_pair(scanner, ca)
        if not pair:
            continue
        stats["candidates"] += 1
        safety_used = _consider(state, scanner, token, chat_id, source, ca, pair, stats, safety_used)
    scanner.log(f"gecko_trending: candidates {stats['candidates']}, passed {stats['passed']}, posted {stats['posted']}")
    return stats


def run(state, scanner, token, chat_id, dry_run, deadline=None):
    out = {}
    for name, fn in (
        ("pump_graduating", run_pump_graduating),
        ("fresh_migration", run_fresh_migration),
        ("gecko_trending", run_gecko_trending),
    ):
        try:
            out[name] = fn(state, scanner, token, chat_id, dry_run, deadline)
        except Exception as exc:
            scanner.log(name, "error:", type(exc).__name__)
            out[name] = {"candidates": 0, "passed": 0, "posted": 0}
    return out

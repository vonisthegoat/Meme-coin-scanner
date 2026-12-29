"""Terminal wallets source. Free public Solana RPC only. No keys."""
from __future__ import annotations

import json
import os
import time

import decisionlog
import holders
import source_scorecard

HERE = os.path.dirname(os.path.abspath(__file__))
WALLETS_PATH = os.path.join(HERE, "sources", "terminal_wallets.json")
SOURCE = "terminal_wallets"
LANE_TAG = "Source: Terminal wallets"
BUY_WINDOW_SEC = 30 * 60
WALLETS_PER_RUN = 18
SIG_LIMIT = 6
TX_CAP = 16
RPC_TIMEOUT = 6
SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
SKIP_MINTS = {SOL_MINT, USDC_MINT}


def load_wallets(path=None):
    """Return list of {name, wallet, group}. Extra rows in the JSON are picked up automatically."""
    target = path or WALLETS_PATH
    try:
        with open(target) as handle:
            raw = json.load(handle)
    except (OSError, ValueError):
        return []
    out = []
    if not isinstance(raw, dict):
        return out
    for group in ("devs", "traders", "big_kols"):
        rows = raw.get(group) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 2:
                continue
            name, wallet = str(row[0]).strip(), str(row[1]).strip()
            if name and wallet:
                out.append({"name": name, "wallet": wallet, "group": group})
    return out


def _rpc(method, params, transport=None):
    for url in holders.RPC_URLS:
        result = holders._rpc(url, method, params, transport, RPC_TIMEOUT)
        if result is not None:
            return result, None
    return None, "rpc unavailable"


def _ui_amount(row):
    ui = (row or {}).get("uiTokenAmount") or {}
    raw = ui.get("uiAmount")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    try:
        return float(ui.get("uiAmountString") or 0)
    except (TypeError, ValueError):
        return 0.0


def wallet_deltas(tx, wallet):
    """Mint -> token balance change for this wallet. Positive means the wallet received tokens."""
    meta = (tx or {}).get("meta") or {}
    pre = {}
    post = {}
    for row in meta.get("preTokenBalances") or []:
        if isinstance(row, dict) and row.get("owner") == wallet and row.get("mint"):
            pre[row["mint"]] = pre.get(row["mint"], 0.0) + _ui_amount(row)
    for row in meta.get("postTokenBalances") or []:
        if isinstance(row, dict) and row.get("owner") == wallet and row.get("mint"):
            post[row["mint"]] = post.get(row["mint"], 0.0) + _ui_amount(row)
    mints = set(pre) | set(post)
    return {mint: post.get(mint, 0.0) - pre.get(mint, 0.0) for mint in mints if mint not in SKIP_MINTS}


def looks_like_launch(tx, wallet, deltas):
    logs = " ".join(((tx or {}).get("meta") or {}).get("logMessages") or [])
    created = "Instruction: Create" in logs or "Instruction: InitializeMint" in logs
    if not created:
        return []
    return [mint for mint, delta in deltas.items() if delta > 0]


def bought_mints(deltas):
    return [mint for mint, delta in deltas.items() if delta > 0]


def flag_buys(buys, now, window=BUY_WINDOW_SEC):
    """Flag a mint bought by 2+ different traders/KOLs inside the window. One wallet is not enough."""
    by_mint = {}
    for row in buys or []:
        if not isinstance(row, dict):
            continue
        ts = row.get("ts") or 0
        if now - ts > window:
            continue
        mint = row.get("mint")
        wallet = row.get("wallet")
        if not mint or not wallet:
            continue
        by_mint.setdefault(mint, {})[wallet] = row
    flagged = []
    for mint, wallets in by_mint.items():
        if len(wallets) < 2:
            continue
        names = [item.get("name") or item.get("wallet") for item in wallets.values()]
        flagged.append({"mint": mint, "names": names, "why": "2+ tracked wallets bought"})
    return flagged


def run(state, scanner, token, chat_id, dry_run, deadline=None, transport=None):
    log = getattr(scanner, "log", print)
    stats = {"checked": 0, "rpc_errors": 0, "flagged": 0, "passed": 0, "failed": 0, "posted": 0}
    wallets = load_wallets()
    if not wallets:
        log("Terminal wallets skipped: wallet list missing")
        return stats
    book = state.setdefault("terminal_wallets", {})
    if not isinstance(book, dict):
        state["terminal_wallets"] = book = {}
    seen = book.setdefault("last_sig", {})
    if not isinstance(seen, dict):
        book["last_sig"] = seen = {}
    buys = book.setdefault("buys", [])
    if not isinstance(buys, list):
        book["buys"] = buys = []
    cursor = int(book.get("cursor") or 0) % len(wallets)
    batch = []
    for i in range(min(WALLETS_PER_RUN, len(wallets))):
        batch.append(wallets[(cursor + i) % len(wallets)])
    book["cursor"] = (cursor + len(batch)) % len(wallets)

    now = time.time()
    launches = []
    tx_used = 0
    rpc_down = False
    for item in batch:
        if deadline is not None and time.time() >= deadline:
            break
        if rpc_down:
            break
        wallet = item["wallet"]
        sigs, err = _rpc("getSignaturesForAddress", [wallet, {"limit": SIG_LIMIT}], transport)
        stats["checked"] += 1
        if sigs is None:
            stats["rpc_errors"] += 1
            rpc_down = True
            log("Terminal wallets skipped: RPC unavailable")
            break
        if not isinstance(sigs, list):
            stats["rpc_errors"] += 1
            continue
        last = seen.get(wallet)
        fresh = []
        for row in sigs:
            if not isinstance(row, dict):
                continue
            sig = row.get("signature")
            if not sig:
                continue
            if last and sig == last:
                break
            fresh.append(row)
        if sigs and isinstance(sigs[0], dict) and sigs[0].get("signature"):
            seen[wallet] = sigs[0]["signature"]
        # First sight: only look at signatures from the buy window, not the wallet's whole history.
        if not last:
            fresh = [
                row for row in fresh
                if isinstance(row.get("blockTime"), (int, float)) and now - row["blockTime"] <= BUY_WINDOW_SEC
            ]
        for row in fresh:
            if tx_used >= TX_CAP:
                break
            if row.get("err"):
                continue
            tx_used += 1
            tx, tx_err = _rpc(
                "getTransaction",
                [row.get("signature"), {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}],
                transport,
            )
            if tx is None:
                stats["rpc_errors"] += 1
                continue
            deltas = wallet_deltas(tx, wallet)
            ts = row.get("blockTime") or now
            if item["group"] == "devs":
                for mint in looks_like_launch(tx, wallet, deltas):
                    launches.append({"mint": mint, "names": [item["name"]], "why": "dev launch"})
            if item["group"] in ("traders", "big_kols"):
                for mint in bought_mints(deltas):
                    buys.append({
                        "mint": mint, "wallet": wallet, "name": item["name"],
                        "ts": ts, "group": item["group"],
                    })
    # Drop buys outside the window, keep the book small.
    buys[:] = [row for row in buys if isinstance(row, dict) and now - (row.get("ts") or 0) <= BUY_WINDOW_SEC][-200:]
    flagged = launches + flag_buys(buys, now)
    # Unique mints, keep first reason.
    uniq = []
    seen_mints = set()
    for row in flagged:
        mint = row.get("mint")
        if not mint or mint in seen_mints:
            continue
        seen_mints.add(mint)
        uniq.append(row)
    stats["flagged"] = len(uniq)
    distrusted = source_scorecard.is_distrusted(state, SOURCE)
    posted = 0
    for row in uniq:
        mint = scanner.normalize_ca(row["mint"])
        names = ", ".join(row.get("names") or [])
        if mint in (state.get("alerted") or {}):
            decisionlog.record(SOURCE, mint, "", "skip", "already called")
            continue
        if distrusted:
            decisionlog.record(SOURCE, mint, "", "skip", "source auto-distrusted")
            continue
        data, _err = scanner.get_json(f"https://api.dexscreener.com/tokens/v1/solana/{mint}")
        pair = None
        if isinstance(data, list):
            best_liq = -1
            for item in data:
                if not isinstance(item, dict) or str(item.get("chainId") or "") != "solana":
                    continue
                liq = ((item.get("liquidity") or {}).get("usd") or 0)
                if pair is None or liq > best_liq:
                    pair, best_liq = item, liq
        if not pair:
            stats["failed"] += 1
            decisionlog.record(SOURCE, mint, "", "fail", "no DexScreener pair")
            continue
        ok, why, metrics = scanner.prefilter(mint, pair)
        metrics["source"] = SOURCE
        metrics["lane"] = SOURCE
        metrics["lane_tag"] = f"{LANE_TAG} ({names})" if names else LANE_TAG
        if not ok:
            stats["failed"] += 1
            decisionlog.record(SOURCE, mint, metrics.get("sym"), "fail", why)
            continue
        verdict, safe_why, info = scanner.safety_analyze(metrics)
        if verdict != "pass":
            stats["failed"] += 1
            decisionlog.record(SOURCE, mint, metrics.get("sym"), "fail", safe_why)
            continue
        stats["passed"] += 1
        decisionlog.record(SOURCE, mint, metrics.get("sym"), "pass", row.get("why") or "ok")
        if scanner.deliver_alert(state, token, chat_id, metrics, info):
            posted += 1
            stats["posted"] += 1
    log(
        f"Terminal wallets: checked {stats['checked']}, rpc errors {stats['rpc_errors']}, "
        f"flagged {stats['flagged']}, passed {stats['passed']}, failed {stats['failed']}, posted {stats['posted']}"
    )
    return stats

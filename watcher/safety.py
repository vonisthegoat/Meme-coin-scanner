"""Hard safety blocks.

Holder caps and getTokenLargestAccounts live in holders.py (5% / 25% / 5% / 10%).
RugCheck supplies the holder list. When that list is empty, holders.rpc_pcts
calls getTokenLargestAccounts. Missing numbers are a reject.
Bundle math, danger flags, and the LP lock rule match the scanner.
"""
import os
import sys

LP_MIN_LOCKED = 90.0
BUNDLE_TOP_N = 19
SAME_BALANCE_COUNT = 6
SAME_BALANCE_TOL = 0.05
DIST_BUNDLE_COUNT = 12
DIST_BUNDLE_MAX_RATIO = 2.0
DIST_BUNDLE_EACH_UNDER = 1.0

RUG_URL = "https://api.rugcheck.xyz/v1/tokens/{mint}/report"


def num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def window_max_count(vals, max_ratio):
    """vals sorted ascending and positive. Longest run whose max <= min * ratio."""
    best = 0
    j = 0
    for i in range(len(vals)):
        while vals[j] > 0 and vals[i] > vals[j] * max_ratio:
            j += 1
        best = max(best, i - j + 1)
    return best


def bundle_findings(pcts):
    """Same-balance bundle, and the evenly spread distributed-bundle pattern."""
    if not pcts:
        return None
    found = []
    topn = sorted(pcts, reverse=True)[:BUNDLE_TOP_N]
    asc = sorted(p for p in topn if p > 0)
    if len(asc) >= SAME_BALANCE_COUNT:
        ratio = (1 + SAME_BALANCE_TOL) / (1 - SAME_BALANCE_TOL)
        n = window_max_count(asc, ratio)
        if n >= SAME_BALANCE_COUNT:
            found.append(f"same-balance bundle ({n} of top {len(topn)} within +-5%)")
    small = [p for p in asc if p < DIST_BUNDLE_EACH_UNDER]
    if len(small) >= DIST_BUNDLE_COUNT:
        n = window_max_count(small, DIST_BUNDLE_MAX_RATIO)
        if n >= DIST_BUNDLE_COUNT:
            found.append(f"distributed bundle ({n} of top {len(topn)} in a narrow band under 1%)")
    return found


def _bundle_text(pcts, risks):
    named = []
    for rk in risks or []:
        if isinstance(rk, dict) and "bundle" in str(rk.get("name") or "").lower():
            named.append(str(rk.get("name")))
    findings = bundle_findings(pcts)
    if findings is None:
        return "; ".join(named) if named else None
    if findings:
        return "; ".join(named + findings)
    checked = min(len(pcts), BUNDLE_TOP_N)
    tail = f"top {checked} holders checked, no same-balance or distributed bundle"
    if named:
        return "; ".join(named) + "; " + tail
    return tail


def _pools(report):
    pools = set()
    known = report.get("knownAccounts") if isinstance(report.get("knownAccounts"), dict) else {}
    pools.update(k for k in known.keys() if k)
    for mk in report.get("markets") or []:
        if not isinstance(mk, dict):
            continue
        for key in ("pubkey", "liquidityA", "liquidityB", "mintLP"):
            if mk.get(key):
                pools.add(mk[key])
    return pools


def _supply_raw(report):
    for mk in report.get("markets") or []:
        if not isinstance(mk, dict):
            continue
        supply = (mk.get("mintAAccount") or {}).get("supply") if isinstance(mk.get("mintAAccount"), dict) else None
        if supply:
            return num(supply, 0)
    tok = report.get("token") if isinstance(report.get("token"), dict) else {}
    return num(tok.get("supply"), 0)


def _creator_pct(report, holders, supply):
    creator = report.get("creator")
    creator_pct = 0.0
    known = bool(creator) or report.get("creatorBalance") is not None
    for h in holders:
        if creator and creator in (h.get("address"), h.get("owner")):
            creator_pct = max(creator_pct, num(h.get("pct")))
    if supply and report.get("creatorBalance") is not None:
        creator_pct = max(creator_pct, num(report.get("creatorBalance")) / supply * 100)
    return creator_pct, known


def _insiders(report, supply):
    if "insiderNetworks" not in report:
        return None, None
    nets = report.get("insiderNetworks") or []
    if nets and not supply:
        return None, None
    pcts = [(num(n.get("currentHolding")) / supply * 100) if supply else 0.0 for n in nets if isinstance(n, dict)]
    total = sum(pcts)
    one = max(pcts) if pcts else 0.0
    return total, one


def _lp_problem(report):
    """Scanner rule: non-PumpSwap pools must report a lock, and it must be high."""
    markets = report.get("markets")
    if not isinstance(markets, list) or not markets:
        return "no market data", None
    bits = []
    for mk in markets:
        if not isinstance(mk, dict):
            continue
        mt = str(mk.get("marketType") or "").lower()
        lp = mk.get("lp") if isinstance(mk.get("lp"), dict) else {}
        usd = num(lp.get("quoteUSD")) + num(lp.get("baseUSD"))
        if mt in ("pump_fun_amm", "pumpswap", "pump_fun", "pumpfun"):
            if lp.get("lpLockedPct") is not None:
                bits.append(f"{num(lp.get('lpLockedPct')):.0f}% locked/burned ({mt})")
            else:
                bits.append(f"{mt}; lock % not reported")
            continue
        if usd < 2000:
            continue
        if lp.get("lpLockedPct") is None:
            return f"LP lock unknown ({mt})", "; ".join(bits + [f"{mt}; lock % not reported"])
        locked = num(lp.get("lpLockedPct"))
        bits.append(f"{locked:.0f}% locked/burned ({mt})")
        if locked < LP_MIN_LOCKED:
            return f"LP not locked ({locked:.0f}% on {mt})", "; ".join(bits)
    return None, ("; ".join(bits) if bits else None)


def _holders():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    import holders
    return holders


def evaluate(report, mint, rpc_fetcher=None):
    """Return (ok, reason, info). A failed check or a missing number is not a pass.

    rpc_fetcher is only for tests. Live calls use holders.rpc_pcts.
    """
    if not isinstance(report, dict):
        return False, "RugCheck data missing", {}
    for key in ("risks", "rugged", "mintAuthority", "freezeAuthority", "topHolders", "markets"):
        if key not in report:
            return False, f"RugCheck missing {key}", {}
    lib = _holders()
    pools = _pools(report)
    skip = lib.exclusion_set(str(mint or ""), pools)
    holder_rows = [
        h for h in (report.get("topHolders") or [])
        if isinstance(h, dict) and h.get("address") not in skip and h.get("owner") not in skip
    ]
    pcts = lib.wallet_pcts(report.get("topHolders"), skip)
    source = "rugcheck"
    if not pcts:
        source = "solana-rpc"
        fetched = rpc_fetcher(mint) if rpc_fetcher is not None else lib.rpc_pcts(str(mint or ""), exclude=pools)
        pcts = list(fetched or [])
    supply = _supply_raw(report)
    creator_pct, creator_known = _creator_pct(report, holder_rows, supply)
    ins_total, ins_one = _insiders(report, supply)
    insider_known = ins_total is not None
    risks = report.get("risks") or []
    lp_why, lp_text = _lp_problem(report)
    score = report.get("score_normalised") if isinstance(report.get("score_normalised"), (int, float)) else None
    info = {
        "creator_pct": creator_pct if creator_known else None,
        "creator_known": creator_known,
        "insiders": ins_total if insider_known else None,
        "insiders_known": insider_known,
        "insider_one": ins_one,
        "top_wallet": max(pcts) if pcts else None,
        "top_wallet_known": bool(pcts),
        "top10": sum(sorted(pcts, reverse=True)[:10]) if pcts else None,
        "top10_known": bool(pcts),
        "holders_source": source if pcts else "",
        "bundle": _bundle_text(pcts, risks),
        "mint_off": report.get("mintAuthority") is None,
        "freeze_off": report.get("freezeAuthority") is None,
        "lp": lp_text,
        "score": score,
        "score_known": score is not None,
        "holders": report.get("totalHolders"),
    }
    if lp_why:
        return False, lp_why, info
    if report.get("rugged"):
        return False, "RugCheck says rugged", info
    if report.get("mintAuthority") is not None:
        return False, "mint authority set", info
    if report.get("freezeAuthority") is not None:
        return False, "freeze authority set", info
    for rk in risks:
        if not isinstance(rk, dict):
            continue
        name = str(rk.get("name") or "")
        if "copycat" in name.lower() or "bundle" in name.lower() or "rug" in name.lower():
            return False, f"rug flag: {name}", info
        if str(rk.get("level") or "").lower() == "danger":
            return False, f"danger risk: {name}", info
    ok, why = lib.judge(
        pcts,
        creator_pct,
        creator_known,
        ins_total if insider_known else None,
        insider_known,
    )
    if not ok:
        return False, why, info
    if insider_known and isinstance(ins_one, (int, float)) and ins_one > lib.INSIDER_MAX_PCT:
        return False, f"one insider network holds {ins_one:.1f}%", info
    for finding in bundle_findings(pcts) or []:
        return False, finding, info
    return True, "ok", info


def fetch_report(mint):
    from net import get_text
    import json
    text, err = get_text(RUG_URL.format(mint=mint), tries=3, timeout=15)
    if err or not text:
        return None, err or "empty"
    try:
        data = json.loads(text)
    except ValueError:
        return None, "bad json"
    if not isinstance(data, dict):
        return None, "not an object"
    return data, None

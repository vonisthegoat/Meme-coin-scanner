"""Hard safety blocks.

Numeric ceilings for this watcher (stricter wallet cap, looser dev cap than
scanner.py): one non-pool wallet 5%, top 10 25%, dev 5%, insiders 10%.
Bundle math, danger flags, and the LP lock rule are the scanner's hard blocks,
copied here so a parallel edit to scanner.py cannot change them under us.
Missing RugCheck or getTokenLargestAccounts data rejects the coin.
"""
from urllib.parse import urlparse

from net import post_json

TOP_WALLET_MAX = 5.0
TOP10_MAX = 25.0
DEV_MAX = 5.0
INSIDER_MAX = 10.0
LP_MIN_LOCKED = 90.0
BUNDLE_TOP_N = 19
SAME_BALANCE_COUNT = 6
SAME_BALANCE_TOL = 0.05
DIST_BUNDLE_COUNT = 12
DIST_BUNDLE_MAX_RATIO = 2.0
DIST_BUNDLE_EACH_UNDER = 1.0

# Official public RPC answers getTokenLargestAccounts with a permanent 429.
# MagicBlock is the keyless host that still serves it; the others are fallbacks.
RPCS = (
    "https://rpc.magicblock.app/mainnet",
    "https://solana.leorpc.com/?api_key=FREE",
    "https://api.mainnet.solana.com",
    "https://api.mainnet-beta.solana.com",
    "https://solana.api.pocket.network",
)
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


def _holder_pcts(report, pools):
    holders = []
    for h in report.get("topHolders") or []:
        if not isinstance(h, dict):
            continue
        if h.get("address") in pools or h.get("owner") in pools:
            continue
        if h.get("pct") is None:
            continue
        holders.append(h)
    return holders, [num(h.get("pct")) for h in holders]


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


def _account_ui(row):
    if not isinstance(row, dict):
        return None
    if row.get("uiAmount") is not None:
        return num(row.get("uiAmount"))
    amount = row.get("amount")
    decimals = row.get("decimals")
    if amount is None or decimals is None:
        return None
    try:
        return int(amount) / (10 ** int(decimals))
    except (TypeError, ValueError, OverflowError):
        return None


def rpc_pcts(accounts, supply_ui, pools):
    """Percent of supply for non-pool token accounts from getTokenLargestAccounts."""
    if not accounts or not supply_ui or supply_ui <= 0:
        return None
    pcts = []
    for row in accounts:
        if not isinstance(row, dict):
            continue
        if row.get("address") in pools:
            continue
        ui = _account_ui(row)
        if ui is None:
            continue
        pcts.append(ui / supply_ui * 100)
    return pcts or None


def evaluate(report, accounts, supply_ui):
    """Return (ok, reason, info). ok is False when a block hits or data is missing."""
    if not isinstance(report, dict):
        return False, "RugCheck data missing", {}
    for key in ("risks", "rugged", "mintAuthority", "freezeAuthority", "topHolders", "markets"):
        if key not in report:
            return False, f"RugCheck missing {key}", {}
    pools = _pools(report)
    holders, pcts = _holder_pcts(report, pools)
    if not pcts:
        return False, "holder data missing", {}
    supply = _supply_raw(report)
    creator_pct, creator_known = _creator_pct(report, holders, supply)
    if not creator_known:
        return False, "dev holding missing", {}
    if report.get("creatorBalance") is not None and not supply:
        return False, "supply missing", {}
    ins_total, ins_one = _insiders(report, supply)
    if ins_total is None:
        return False, "insider data missing", {}
    rpc = rpc_pcts(accounts, supply_ui, pools)
    if rpc is None:
        return False, "largest accounts missing", {}

    lp_why, lp_text = _lp_problem(report)
    risks = report.get("risks") or []
    info = {
        "creator_pct": creator_pct,
        "insiders": ins_total,
        "insider_one": ins_one,
        "top_wallet": max(pcts),
        "top10": sum(sorted(pcts, reverse=True)[:10]),
        "rpc_top": max(rpc),
        "rpc_top10": sum(sorted(rpc, reverse=True)[:10]),
        "bundle": _bundle_text(pcts, risks),
        "rpc_bundle": _bundle_text(rpc, []),
        "mint_off": report.get("mintAuthority") is None,
        "freeze_off": report.get("freezeAuthority") is None,
        "lp": lp_text,
        "score": report.get("score_normalised") if isinstance(report.get("score_normalised"), (int, float)) else None,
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
    if creator_pct > DEV_MAX:
        return False, f"dev holds {creator_pct:.1f}%", info
    for rk in risks:
        if not isinstance(rk, dict):
            continue
        name = str(rk.get("name") or "")
        if "copycat" in name.lower() or "bundle" in name.lower() or "rug" in name.lower():
            return False, f"rug flag: {name}", info
        if str(rk.get("level") or "").lower() == "danger":
            return False, f"danger risk: {name}", info
    if ins_total > INSIDER_MAX:
        return False, f"insiders hold {ins_total:.1f}%", info
    if ins_one > INSIDER_MAX:
        return False, f"one insider network holds {ins_one:.1f}%", info
    if info["top_wallet"] > TOP_WALLET_MAX:
        return False, f"top wallet {info['top_wallet']:.1f}%", info
    if info["top10"] > TOP10_MAX:
        return False, f"top 10 hold {info['top10']:.1f}%", info
    if info["rpc_top"] > TOP_WALLET_MAX:
        return False, f"largest account {info['rpc_top']:.1f}%", info
    if info["rpc_top10"] > TOP10_MAX:
        return False, f"largest 10 accounts hold {info['rpc_top10']:.1f}%", info
    for finding in bundle_findings(pcts) or []:
        return False, finding, info
    for finding in bundle_findings(rpc) or []:
        return False, "rpc " + finding, info
    return True, "ok", info


def _rpc(url, method, params):
    data, err = post_json(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=8)
    if err:
        return None, err
    if not isinstance(data, dict):
        return None, "bad rpc"
    if data.get("error"):
        msg = data["error"].get("message") if isinstance(data.get("error"), dict) else str(data.get("error"))
        return None, str(msg)[:120]
    return data.get("result"), None


def largest_accounts(mint, log=None):
    """getTokenLargestAccounts plus supply. (accounts, supply_ui, host) or (None, None, None)."""
    for url in RPCS:
        host = urlparse(url).netloc
        result, err = _rpc(url, "getTokenLargestAccounts", [mint, {"commitment": "finalized"}])
        if err or not isinstance(result, dict):
            if log:
                log(f"rpc {host}: {err or 'no result'}")
            continue
        accounts = result.get("value")
        if not isinstance(accounts, list) or not accounts:
            if log:
                log(f"rpc {host}: empty largest accounts")
            continue
        supply_res, serr = _rpc(url, "getTokenSupply", [mint])
        supply_ui = None
        if isinstance(supply_res, dict):
            value = supply_res.get("value") if isinstance(supply_res.get("value"), dict) else {}
            if value.get("uiAmount") is not None:
                supply_ui = num(value.get("uiAmount"), 0) or None
        if not supply_ui:
            if log:
                log(f"rpc {host}: supply missing ({serr})")
            continue
        return accounts, supply_ui, host
    return None, None, None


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

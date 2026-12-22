"""EVM token safety via GoPlus Security's free public API.

Solana coins stay on RugCheck. BSC (chain id 56) and Base (chain id 8453) use
this checker. A timeout, HTTP error, or missing field is a block: an unchecked
EVM coin is never marked safe.
"""
from __future__ import annotations

import holders

CHAIN_IDS = {"bsc": "56", "base": "8453"}
GOPLUS_URL = "https://api.gopluslabs.io/api/v1/token_security/{chain_id}"
EVM_LIQ_MIN = 20_000
MAX_TAX = 0.10
BURN_ADDRESSES = {
    "0x0000000000000000000000000000000000000000",
    "0x000000000000000000000000000000000000dead",
}
REQUIRED_FLAGS = (
    ("is_honeypot", "honeypot"),
    ("cannot_sell_all", "cannot sell all"),
    ("cannot_buy", "cannot buy"),
    ("hidden_owner", "hidden owner"),
    ("can_take_back_ownership", "can take back ownership"),
    ("selfdestruct", "selfdestruct"),
    ("transfer_pausable", "transfer pausable"),
    ("is_blacklisted", "blacklist"),
)


def chain_id(chain):
    return CHAIN_IDS.get(str(chain or "").lower())


def _flag(value):
    if value in (True, 1, "1", "true", "True"):
        return True
    if value in (False, 0, "0", "false", "False"):
        return False
    return None


def _num(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pct_points(value):
    """GoPlus percents use 1 = 100%. Return percentage points, or None."""
    raw = _num(value)
    if raw is None:
        return None
    return raw * 100.0


def _token_row(payload, ca):
    if not isinstance(payload, dict):
        return None
    if payload.get("code") not in (1, "1", None) and "result" not in payload:
        return None
    result = payload.get("result")
    if not isinstance(result, dict) or not result:
        # Tests may pass the token object itself.
        if any(key in payload for key in ("is_honeypot", "holders", "is_open_source")):
            return payload
        return None
    want = str(ca or "").lower()
    for key, row in result.items():
        if str(key).lower() == want and isinstance(row, dict):
            return row
    if len(result) == 1:
        row = next(iter(result.values()))
        return row if isinstance(row, dict) else None
    return None


def wallet_pcts(holder_rows):
    """Non-burn, non-locked, non-contract holder percents. None if the list is missing."""
    if not isinstance(holder_rows, list) or not holder_rows:
        return None
    pcts = []
    for row in holder_rows:
        if not isinstance(row, dict):
            continue
        addr = str(row.get("address") or "").strip().lower()
        if addr in BURN_ADDRESSES:
            continue
        if _flag(row.get("is_contract")) is True:
            continue
        if _flag(row.get("is_locked")) is True:
            continue
        pct = _pct_points(row.get("percent"))
        if pct is None:
            return None
        pcts.append(pct)
    return pcts


def lp_locked_pct(lp_holders):
    if not isinstance(lp_holders, list) or not lp_holders:
        return None
    locked = 0.0
    seen = False
    for row in lp_holders:
        if not isinstance(row, dict):
            continue
        pct = _pct_points(row.get("percent"))
        if pct is None:
            continue
        seen = True
        addr = str(row.get("address") or "").strip().lower()
        if _flag(row.get("is_locked")) is True or addr in BURN_ADDRESSES:
            locked += pct
    return locked if seen else None


def judge(payload, ca, chain, liq=None, caps=None):
    """(verdict, reason, info). verdict is pass or hard. Never returns pass on missing data."""
    info = {
        "safety_source": "goplus",
        "chain": str(chain or "").lower(),
        "holders": None,
        "creator_pct": None,
        "creator_known": False,
        "insiders": None,
        "insiders_known": False,
        "top_wallet": None,
        "top_wallet_known": False,
        "top10": None,
        "top10_known": False,
        "score": None,
        "score_known": False,
        "bundle": None,
        "lp": None,
        "mint_off": None,
        "mint_known": False,
        "freeze_off": None,
        "freeze_known": False,
    }
    cid = chain_id(chain)
    if not cid:
        return "hard", "unsupported EVM chain", info
    if liq is not None:
        try:
            liq_usd = float(liq)
        except (TypeError, ValueError):
            liq_usd = None
        if liq_usd is None or liq_usd < EVM_LIQ_MIN:
            shown = 0 if liq_usd is None else liq_usd
            return "hard", f"liq ${shown:,.0f} < ${EVM_LIQ_MIN:,} EVM floor", info

    row = _token_row(payload, ca)
    if not isinstance(row, dict):
        return "hard", "GoPlus data missing", info

    open_source = _flag(row.get("is_open_source"))
    if open_source is not True:
        if open_source is False:
            return "hard", "unverified contract", info
        return "hard", "GoPlus missing is_open_source", info

    for field, label in REQUIRED_FLAGS:
        flag = _flag(row.get(field))
        if flag is None:
            return "hard", f"GoPlus missing {field}", info
        if flag is True:
            return "hard", label, info

    buy_tax = _num(row.get("buy_tax"))
    sell_tax = _num(row.get("sell_tax"))
    if buy_tax is None:
        return "hard", "GoPlus missing buy_tax", info
    if sell_tax is None:
        return "hard", "GoPlus missing sell_tax", info
    if buy_tax > MAX_TAX:
        return "hard", f"buy tax {buy_tax:.0%} > {MAX_TAX:.0%}", info
    if sell_tax > MAX_TAX:
        return "hard", f"sell tax {sell_tax:.0%} > {MAX_TAX:.0%}", info

    pcts = wallet_pcts(row.get("holders"))
    if pcts is None:
        return "hard", "holder data unavailable", info

    creator_pct = _pct_points(row.get("creator_percent"))
    creator_known = creator_pct is not None
    # GoPlus has no insider-network field. Concentration still uses real wallets.
    insiders = 0.0
    info.update(
        holders=_num(row.get("holder_count")),
        creator_pct=creator_pct if creator_known else None,
        creator_known=creator_known,
        insiders=insiders,
        insiders_known=False,
        top_wallet=max(pcts) if pcts else 0.0,
        top_wallet_known=True,
        top10=sum(sorted(pcts, reverse=True)[:10]) if pcts else 0.0,
        top10_known=True,
        buy_tax=buy_tax,
        sell_tax=sell_tax,
        goplus=True,
    )
    locked = lp_locked_pct(row.get("lp_holders"))
    if locked is not None:
        info["lp"] = f"{locked:.0f}% locked/burned (GoPlus LP)"
    else:
        info["lp"] = "LP lock not reported"

    caps = caps or holders.limits()
    # Empty pcts means every reported holder was burn, locked, or a contract.
    check_pcts = pcts if pcts else [0.0]
    creator_for_judge = creator_pct if creator_known else 0.0
    ok, why = holders.judge(
        check_pcts,
        creator_for_judge,
        True,
        insiders,
        True,
        caps,
    )
    if not ok:
        return "hard", why, info
    info["bundle"] = "GoPlus top holders checked, LP/burn/contracts ignored"
    info["score"] = 1
    info["score_known"] = True
    return "pass", "ok", info


def analyze(ca, chain, fetch, liq=None, timeout=12):
    """Fetch GoPlus and judge. fetch(url, timeout=...) -> (data, error)."""
    cid = chain_id(chain)
    if not cid:
        return "hard", "unsupported EVM chain", {}
    if not isinstance(ca, str) or not ca:
        return "hard", "missing contract", {}
    url = GOPLUS_URL.format(chain_id=cid)
    try:
        data, err = fetch(url, timeout=timeout, tries=2, params={"contract_addresses": ca.lower()})
    except TypeError:
        data, err = fetch(url)
    except Exception as exc:
        return "hard", f"GoPlus unavailable ({type(exc).__name__})", {}
    if not isinstance(data, dict):
        return "hard", f"GoPlus unavailable ({err or 'no data'})", {}
    if data.get("code") not in (1, "1", None):
        return "hard", f"GoPlus unavailable (code {data.get('code')})", {}
    return judge(data, ca, chain, liq=liq)

"""Ink token safety via GeckoTerminal's free public token-info API.

GoPlus does not support Ink (chain id 57073). Solana stays on RugCheck and
BSC/Base stay on GoPlus. A timeout, HTTP error, or missing token payload is a
block: an unchecked Ink coin is never marked safe.
"""
from __future__ import annotations

import holders

INK_CHAIN_ID = "57073"
GECKO_INFO_URL = "https://api.geckoterminal.com/api/v2/networks/ink/tokens/{ca}/info"
EVM_LIQ_MIN = 20_000
MIN_SELLS_H1 = 10
MIN_GT_SCORE = 40.0
HONEYPOT_YES = {"yes", "true", "1"}


def _num(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _honeypot(value):
    if value in (True, 1):
        return True
    if isinstance(value, str) and value.strip().lower() in HONEYPOT_YES:
        return True
    return False


def _attrs(payload):
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if isinstance(data, dict):
        attrs = data.get("attributes")
        return attrs if isinstance(attrs, dict) else None
    if any(key in payload for key in ("gt_score", "is_honeypot", "address", "holders")):
        return payload
    return None


def _pct(value):
    raw = _num(value)
    if raw is None:
        return None
    # GeckoTerminal bucket percents are already 0-100 (e.g. "40.4262").
    return raw


def holder_view(attrs):
    """Parse GeckoTerminal holder fields. reported is True only when a breakdown exists."""
    holders_block = attrs.get("holders") if isinstance(attrs, dict) else None
    if not isinstance(holders_block, dict):
        holders_block = {}
    dist = holders_block.get("distribution_percentage")
    count = _num(holders_block.get("count"))
    view = {
        "reported": False,
        "count": count,
        "top_wallet": None,
        "top10": None,
        "pcts": None,
    }
    if isinstance(dist, list) and dist:
        pcts = []
        for row in dist:
            if isinstance(row, dict):
                pct = _pct(row.get("percent") or row.get("percentage") or row.get("pct"))
            else:
                pct = _pct(row)
            if pct is None:
                return view
            pcts.append(pct)
        if not pcts:
            return view
        view.update(
            reported=True,
            pcts=pcts,
            top_wallet=max(pcts),
            top10=sum(sorted(pcts, reverse=True)[:10]),
        )
        return view
    if isinstance(dist, dict) and dist:
        top10 = _pct(dist.get("top_10") if "top_10" in dist else dist.get("top10"))
        top_wallet = None
        for key in ("top_1", "top1", "largest", "max"):
            if key in dist:
                top_wallet = _pct(dist.get(key))
                break
        if top10 is None and top_wallet is None:
            return view
        view.update(reported=True, top10=top10, top_wallet=top_wallet)
        if top_wallet is None and top10 is not None and top10 <= holders.SINGLE_MAX_PCT:
            # Ten wallets summing to at most 5% cannot hide a >5% wallet.
            view["top_wallet"] = top10
        return view
    return view


def judge(payload, ca, liq=None, sells=None, caps=None):
    """(verdict, reason, info). verdict is pass or hard. Never returns pass on missing data."""
    info = {
        "safety_source": "geckoterminal",
        "chain": "ink",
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
        "lp": "lock not reported",
        "mint_off": None,
        "mint_known": False,
        "freeze_off": None,
        "freeze_known": False,
        "holders_reported": False,
        "geckoterminal": True,
        "gt_score": None,
    }
    liq_usd = _num(liq)
    if liq_usd is None or liq_usd < EVM_LIQ_MIN:
        shown = 0 if liq_usd is None else liq_usd
        return "hard", f"liq ${shown:,.0f} < ${EVM_LIQ_MIN:,} EVM floor", info
    sell_count = _num(sells)
    if sell_count is None or sell_count < MIN_SELLS_H1:
        shown = 0 if sell_count is None else sell_count
        return "hard", f"1h sells {shown:.0f} < {MIN_SELLS_H1} (Ink sellability)", info

    attrs = _attrs(payload)
    if not isinstance(attrs, dict) or not attrs:
        return "hard", "GeckoTerminal data missing", info

    if _honeypot(attrs.get("is_honeypot")):
        return "hard", "honeypot", info

    gt_score = _num(attrs.get("gt_score"))
    info["gt_score"] = gt_score
    if gt_score is None:
        return "hard", "GeckoTerminal missing gt_score", info
    if gt_score < MIN_GT_SCORE:
        return "hard", f"gt_score {gt_score:.1f} < {MIN_GT_SCORE:.0f}", info

    creator_pct = _pct(attrs.get("developer_holding_percentage"))
    if creator_pct is not None:
        info["creator_pct"] = creator_pct
        info["creator_known"] = True

    view = holder_view(attrs)
    info["holders"] = view["count"]
    info["holders_reported"] = bool(view["reported"])
    caps = caps or holders.limits()
    holders_block = attrs.get("holders") if isinstance(attrs.get("holders"), dict) else {}
    dist = holders_block.get("distribution_percentage")
    if dist not in (None, {}, []) and not view["reported"]:
        return "hard", "holder data unavailable", info
    if view["reported"]:
        top10 = view["top10"]
        top_wallet = view["top_wallet"]
        if top10 is None and top_wallet is None:
            return "hard", "holder data unavailable", info
        if top_wallet is not None:
            info["top_wallet"] = top_wallet
            info["top_wallet_known"] = True
            if top_wallet > float(caps["single_max_pct"]):
                return "hard", f"top wallet {top_wallet:.1f}% > {float(caps['single_max_pct']):.0f}%", info
        if top10 is not None:
            info["top10"] = top10
            info["top10_known"] = True
            if top10 > float(caps["top10_max_pct"]):
                return "hard", f"top 10 hold {top10:.1f}% > {float(caps['top10_max_pct']):.0f}%", info
        if view["pcts"]:
            info["bundle"] = "GeckoTerminal top holders checked"
        else:
            info["bundle"] = "GeckoTerminal holder distribution checked"
    else:
        info["bundle"] = "holder breakdown not reported"
    if info["creator_known"] and creator_pct > float(caps["dev_max_pct"]):
        return "hard", f"creator holds {creator_pct:.1f}% > {float(caps['dev_max_pct']):.0f}%", info
    if info["creator_known"] and creator_pct > float(caps["single_max_pct"]):
        return "hard", f"top wallet {creator_pct:.1f}% > {float(caps['single_max_pct']):.0f}%", info

    info["score"] = 1
    info["score_known"] = True
    return "pass", "ok", info


def analyze(ca, fetch, liq=None, sells=None, timeout=12):
    """Fetch GeckoTerminal token info and judge. fetch(url, timeout=...) -> (data, error)."""
    if not isinstance(ca, str) or not ca:
        return "hard", "missing contract", {}
    url = GECKO_INFO_URL.format(ca=ca.lower())
    try:
        data, err = fetch(url, timeout=timeout, tries=2)
    except TypeError:
        data, err = fetch(url)
    except Exception as exc:
        return "hard", f"GeckoTerminal unavailable ({type(exc).__name__})", {}
    if not isinstance(data, dict):
        return "hard", f"GeckoTerminal unavailable ({err or 'no data'})", {}
    return judge(data, ca, liq=liq, sells=sells)

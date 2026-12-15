"""pump.fun bonding-curve reads from Solana RPC: real fill and trade velocity.

Free public RPC only. Any failed read returns None, and the early lane treats
None as a reject, never as a pass. Nothing here loosens a holder check.

Why: DMR (Dec 15 2026) sat at $4K-$7K on the curve for 20 minutes at about
5 trades a minute, then jumped to 400+ trades a minute at about $8.6K MC and
graduated 15 minutes later on its way to $1M. The early lane saw it at $11.5K
and $18K but rejected it only for "no socials; fill rate unknown", because the
DexScreener curve pair carries no reserves. This module supplies both facts.
"""
import base64
import struct
import time

import holders


def _first(method, params, transport=None, timeout=8):
    for url in holders.RPC_URLS:
        result = holders._rpc(url, method, params, transport, timeout)
        if result is not None:
            return result
    return None


def parse_curve(raw):
    """Decode the bonding-curve account. None if the bytes are too short."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 49:
        return None
    vtok, vsol, rtok, rsol, supply = struct.unpack_from("<5Q", raw, 8)
    return {
        "virtual_token_reserves": vtok,
        "virtual_sol_reserves": vsol,
        "real_token_reserves": rtok,
        "real_sol_reserves": rsol,
        "token_total_supply": supply,
        "complete": bool(raw[48]),
    }


def curve_state(mint, transport=None):
    """Bonding-curve state for a pump.fun mint, or None when RPC has nothing."""
    pda = holders.bonding_curve_pda(mint)
    if not pda:
        return None
    info = _first("getAccountInfo", [pda, {"encoding": "base64"}], transport)
    value = (info or {}).get("value") if isinstance(info, dict) else None
    if not isinstance(value, dict):
        return None
    data = value.get("data")
    if not isinstance(data, list) or not data:
        return None
    try:
        raw = base64.b64decode(data[0])
    except (ValueError, TypeError):
        return None
    state = parse_curve(raw)
    if state:
        state["address"] = pda
    return state


def curve_fill(state):
    """Share of the curve filled, 1.0 once complete. None without a state."""
    if not isinstance(state, dict):
        return None
    if state.get("complete"):
        return 1.0
    return holders.fill_rate(state.get("virtual_sol_reserves"))


def velocity_from_sigs(sigs, now, recent_s=120, prior_s=300):
    """Successful trades in the last recent_s seconds and the per-minute rate before that."""
    if not isinstance(sigs, list):
        return None
    recent = prior = 0
    for row in sigs:
        if not isinstance(row, dict) or row.get("err") is not None:
            continue
        t = row.get("blockTime")
        if not isinstance(t, (int, float)):
            continue
        age = now - t
        if 0 <= age < recent_s:
            recent += 1
        elif recent_s <= age < recent_s + prior_s:
            prior += 1
    return {
        "recent": recent,
        "recent_per_min": recent * 60.0 / recent_s,
        "prior_per_min": prior * 60.0 / prior_s,
    }


def tx_velocity(account, now=None, transport=None, limit=400):
    if not account:
        return None
    sigs = _first("getSignaturesForAddress", [account, {"limit": limit}], transport)
    return velocity_from_sigs(sigs, now if now is not None else time.time())


def is_burst(vel, cfg):
    """True on a sudden trade surge, False when calm, None when unknown."""
    if not isinstance(vel, dict):
        return None
    need = float(cfg.get("burst_min_tx_2m", 60))
    ratio = float(cfg.get("burst_ratio", 3.0))
    if vel.get("recent", 0) < need:
        return False
    base = max(float(vel.get("prior_per_min") or 0.0), 1.0)
    rate = vel.get("recent_per_min", 0.0)
    # A jump from a quiet base, or a surge that is still running hard.
    return rate >= ratio * base or rate >= float(cfg.get("burst_sustained_per_min", 60))

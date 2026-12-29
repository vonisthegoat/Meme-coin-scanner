"""Hard holder block used by every lane.

Missing holder, creator, or insider numbers are a reject. Pool, bonding-curve,
burn, and known program accounts are not treated as wallets.

Solana RPC getTokenLargestAccounts is the fallback when RugCheck has no
topHolders. Public RPC often returns 429 from a GitHub runner; that is still
a reject, not a pass.
"""
import base64
import hashlib

import requests

import settings

SINGLE_MAX_PCT = 5.0
TOP10_MAX_PCT = 25.0
DEV_MAX_PCT = 5.0
INSIDER_MAX_PCT = 10.0

BURN_OWNERS = {
    "1nc1nerator11111111111111111111111111111111",
    "11111111111111111111111111111111",
}
PROGRAM_OWNERS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
    "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA",
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C",
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB",
}
POOL_PROGRAMS = {
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA",
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C",
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB",
}
PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
RPC_URLS = ("https://api.mainnet-beta.solana.com",)
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_P = 2 ** 255 - 19


def limits():
    """Floors from config.json. Code never raises these caps."""
    raw = settings.section("holders")
    return {
        "single_max_pct": min(float(raw.get("single_max_pct") or SINGLE_MAX_PCT), SINGLE_MAX_PCT),
        "top10_max_pct": min(float(raw.get("top10_max_pct") or TOP10_MAX_PCT), TOP10_MAX_PCT),
        "dev_max_pct": min(float(raw.get("dev_max_pct") or DEV_MAX_PCT), DEV_MAX_PCT),
        "insider_max_pct": min(float(raw.get("insider_max_pct") or INSIDER_MAX_PCT), INSIDER_MAX_PCT),
    }


def b58decode(text):
    n = 0
    for ch in text:
        n = n * 58 + _B58.index(ch)
    pad = len(text) - len(text.lstrip("1"))
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * pad + raw


def b58encode(raw):
    n = int.from_bytes(raw, "big")
    chars = []
    while n:
        n, rem = divmod(n, 58)
        chars.append(_B58[rem])
    pad = 0
    for byte in raw:
        if byte == 0:
            pad += 1
        else:
            break
    return "1" * pad + "".join(reversed(chars or ["1"]))


def _modinv(x):
    return pow(x, _P - 2, _P)


def _on_curve(data):
    """True when a 32-byte point is a valid ed25519 point. PDAs are off-curve."""
    if len(data) != 32:
        return False
    y = int.from_bytes(data, "little") & ((1 << 255) - 1)
    if y >= _P:
        return False
    y2 = (y * y) % _P
    d = (-121665 * _modinv(121666)) % _P
    den = (d * y2 + 1) % _P
    if den == 0:
        return False
    x2 = ((y2 - 1) % _P) * _modinv(den) % _P
    if x2 == 0:
        return True
    return pow(x2, (_P - 1) // 2, _P) == 1


def bonding_curve_pda(mint):
    """pump.fun bonding-curve address for a mint. None if the mint is not base58."""
    try:
        seeds_mint = b58decode(mint)
        program = b58decode(PUMP_PROGRAM)
    except (ValueError, TypeError):
        return None
    if len(seeds_mint) != 32 or len(program) != 32:
        return None
    seed = b"bonding-curve" + seeds_mint
    for bump in range(255, -1, -1):
        digest = hashlib.sha256(seed + bytes([bump]) + program + b"ProgramDerivedAddress").digest()
        if not _on_curve(digest):
            return b58encode(digest)
    return None


def exclusion_set(mint, extra=None):
    skip = set(BURN_OWNERS) | set(PROGRAM_OWNERS)
    if extra:
        skip |= {item for item in extra if item}
    curve = bonding_curve_pda(mint)
    if curve:
        skip.add(curve)
    return skip


def wallet_rows(rows, skip):
    """(owner, pct) for holders that are not pools, the curve, burn, or programs."""
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if row.get("address") in skip or row.get("owner") in skip:
            continue
        pct = row.get("pct")
        owner = row.get("owner") or row.get("address")
        if not owner or isinstance(pct, bool) or not isinstance(pct, (int, float)):
            continue
        out.append((str(owner), float(pct)))
    return out


def live_combined_pct(mint, owners, transport=None, timeout=8):
    """Current combined holding of these owners. None if the live read fails."""
    if not mint or not owners:
        return None
    supply = None
    for url in RPC_URLS:
        supply = _rpc(url, "getTokenSupply", [mint], transport, timeout)
        if supply:
            break
    try:
        supply_amount = float(((supply or {}).get("value") or {}).get("amount"))
    except (TypeError, ValueError):
        return None
    if supply_amount <= 0:
        return None
    total = 0.0
    for owner in owners:
        accounts = None
        for url in RPC_URLS:
            accounts = _rpc(
                url,
                "getTokenAccountsByOwner",
                [owner, {"mint": mint}, {"encoding": "jsonParsed"}],
                transport,
                timeout,
            )
            if accounts is not None:
                break
        if not isinstance(accounts, dict):
            return None
        for row in accounts.get("value") or []:
            info = (((row or {}).get("account") or {}).get("data") or {}).get("parsed") or {}
            amount = ((info.get("info") or {}).get("tokenAmount") or {}).get("amount")
            try:
                total += float(amount)
            except (TypeError, ValueError):
                return None
    return total / supply_amount * 100.0


def wallet_pcts(rows, skip):
    """Percents for holders that are not pools, the curve, burn, or programs."""
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if row.get("address") in skip or row.get("owner") in skip:
            continue
        pct = row.get("pct")
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            continue
        out.append(float(pct))
    return out


def judge(pcts, creator_pct, creator_known, insider_pct, insider_known, caps=None):
    """(ok, reason). Any missing input is a reject."""
    caps = caps or limits()
    if not pcts:
        return False, "holder data unavailable"
    if not creator_known or not isinstance(creator_pct, (int, float)) or isinstance(creator_pct, bool):
        return False, "creator holding unknown"
    if not insider_known or not isinstance(insider_pct, (int, float)) or isinstance(insider_pct, bool):
        return False, "insider data unavailable"
    single = float(caps["single_max_pct"])
    top10_max = float(caps["top10_max_pct"])
    dev_max = float(caps["dev_max_pct"])
    insider_max = float(caps["insider_max_pct"])
    top = max(pcts)
    top10 = sum(sorted(pcts, reverse=True)[:10])
    if top > single:
        return False, f"top wallet {top:.1f}% > {single:.0f}%"
    if top10 > top10_max:
        return False, f"top 10 hold {top10:.1f}% > {top10_max:.0f}%"
    if creator_pct > dev_max:
        return False, f"creator holds {creator_pct:.1f}% > {dev_max:.0f}%"
    if insider_pct > insider_max:
        return False, f"insiders hold {insider_pct:.1f}% > {insider_max:.0f}%"
    return True, "ok"


def _rpc(url, method, params, transport, timeout):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    if transport is not None:
        body = transport(url, payload)
    else:
        try:
            response = requests.post(url, json=payload, timeout=timeout)
        except requests.RequestException:
            return None
        if response.status_code != 200:
            return None
        try:
            body = response.json()
        except ValueError:
            return None
    if not isinstance(body, dict) or body.get("error"):
        return None
    return body.get("result")


def _owner_from_token_account(data_b64):
    try:
        raw = base64.b64decode(data_b64)
    except (ValueError, TypeError):
        return None
    if len(raw) < 64:
        return None
    return b58encode(raw[32:64])


def rpc_pcts(mint, exclude=None, transport=None, timeout=8):
    """Non-pool holder percents from getTokenLargestAccounts. None if the RPC fails."""
    skip = exclusion_set(mint, exclude)
    largest = supply = None
    for url in RPC_URLS:
        largest = _rpc(url, "getTokenLargestAccounts", [mint], transport, timeout)
        supply = _rpc(url, "getTokenSupply", [mint], transport, timeout)
        if largest and supply:
            break
    accounts = ((largest or {}).get("value") if isinstance(largest, dict) else None) or []
    supply_value = ((supply or {}).get("value") if isinstance(supply, dict) else None) or {}
    try:
        supply_amount = float(supply_value.get("amount"))
    except (TypeError, ValueError):
        supply_amount = 0.0
    if not accounts or supply_amount <= 0:
        return None
    pubkeys = [row.get("address") for row in accounts if isinstance(row, dict) and row.get("address")]
    infos = None
    for url in RPC_URLS:
        infos = _rpc(url, "getMultipleAccounts", [pubkeys, {"encoding": "base64"}], transport, timeout)
        if infos:
            break
    values = (infos or {}).get("value") if isinstance(infos, dict) else None
    if not isinstance(values, list):
        return None
    owners = []
    for row, info in zip(accounts, values):
        data = None
        if isinstance(info, dict):
            raw = info.get("data")
            data = raw[0] if isinstance(raw, list) and raw else None
        owner = _owner_from_token_account(data) if data else None
        amount = row.get("amount") if isinstance(row, dict) else None
        try:
            amount_f = float(amount)
        except (TypeError, ValueError):
            continue
        if not owner or owner in skip or (isinstance(row, dict) and row.get("address") in skip):
            continue
        owners.append((owner, amount_f / supply_amount * 100.0))
    if not owners:
        return None
    owner_keys = [owner for owner, _pct in owners]
    owner_info = None
    for url in RPC_URLS:
        owner_info = _rpc(url, "getMultipleAccounts", [owner_keys, {"encoding": "base64"}], transport, timeout)
        if owner_info:
            break
    programs = (owner_info or {}).get("value") if isinstance(owner_info, dict) else None
    pcts = []
    for index, (owner, pct) in enumerate(owners):
        program = None
        if isinstance(programs, list) and index < len(programs) and isinstance(programs[index], dict):
            program = programs[index].get("owner")
        if program in POOL_PROGRAMS or owner in skip:
            continue
        pcts.append(pct)
    return pcts or None


def dev_sold(trades, creator):
    """True / False when trades name a maker. None when a dev sell cannot be seen."""
    if not creator or not isinstance(trades, list):
        return None
    seen = False
    for trade in trades:
        if not isinstance(trade, dict):
            continue
        maker = trade.get("maker") or trade.get("tx_from_address")
        if not maker:
            continue
        seen = True
        kind = str(trade.get("kind") or "").lower()
        if maker == creator and kind == "sell":
            return True
    return False if seen else None


def fill_rate(virtual_sol_lamports, initial=30_000_000_000, graduation=85_000_000_000):
    """Share of the pump.fun curve filled. None when reserves were not provided.

    pump.fun starts near 30 SOL of virtual reserve and graduates around 85 SOL
    of real SOL. This is that public curve, not a measured fill from a second API.
    """
    if isinstance(virtual_sol_lamports, bool) or not isinstance(virtual_sol_lamports, (int, float)):
        return None
    if virtual_sol_lamports <= 0 or graduation <= 0:
        return None
    real = virtual_sol_lamports - initial
    if real <= 0:
        return 0.0
    return min(1.0, real / graduation)

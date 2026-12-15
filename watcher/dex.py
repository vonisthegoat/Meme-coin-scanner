"""DexScreener search and the cheap pair gates (time, liquidity, buys)."""
import re
import time

from net import get_text

SEARCH_URL = "https://api.dexscreener.com/latest/dex/search"
PROFILES_URL = "https://api.dexscreener.com/token-profiles/latest/v1"
TOKENS_URL = "https://api.dexscreener.com/tokens/v1/solana/"

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
IGNORE_MINTS = {SOL_MINT, USDC_MINT}
QUOTES = {SOL_MINT, USDC_MINT}
LIQ_MIN = 8000
BEFORE_POST_SEC = 10 * 60
# Same dump rules as the scanner. A repump still has to be buying, not crashing.
M5_SPIKE_MAX = 50.0
DROP_MAX = 30.0


def _json_body(text, err):
    if err or not text:
        return None, err or "empty"
    import json
    try:
        return json.loads(text), None
    except ValueError:
        return None, "bad json"


def search_pairs(keyword):
    """Solana pairs for one keyword. (pairs, error). A blip is retried, then returned."""
    import time
    from net import SESSION
    err = "no response"
    for i in range(3):
        try:
            r = SESSION.get(SEARCH_URL, params={"q": keyword}, timeout=12)
        except Exception:
            err = "RequestException"
            time.sleep(1.0 * (i + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            err = f"HTTP {r.status_code}"
            if i < 2:
                time.sleep(1.5 * (2 ** i))
                continue
            return None, err
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        try:
            data = r.json()
        except ValueError:
            return None, "bad json"
        pairs = data.get("pairs") if isinstance(data, dict) else None
        if not isinstance(pairs, list):
            return [], None
        sol = [p for p in pairs if isinstance(p, dict) and p.get("chainId") == "solana"]
        return sol, None
    return None, err


def dedupe_pairs(pairs):
    """One pair per mint, preferring the deeper pool."""
    best = {}
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        ca = mint_of(pair)
        if not ca:
            continue
        prev = best.get(ca)
        if prev is None or (_liq(pair) or 0) >= (_liq(prev) or 0):
            best[ca] = pair
    return list(best.values())


def latest_profile_pairs():
    """Latest token profiles, resolved to Solana pairs so we can read name and age.

    The profiles feed has no name or symbol. A failed fetch is not fatal.
    """
    text, err = get_text(PROFILES_URL, tries=2, timeout=12)
    data, err = _json_body(text, err)
    if not isinstance(data, list):
        return [], err or "no profiles"
    mints = []
    for row in data:
        if not isinstance(row, dict):
            continue
        if row.get("chainId") != "solana":
            continue
        mint = row.get("tokenAddress")
        if isinstance(mint, str) and mint and mint not in mints:
            mints.append(mint)
    mints = mints[:60]
    pairs = []
    errors = []
    for i in range(0, len(mints), 30):
        chunk = mints[i:i + 30]
        body, ferr = get_text(TOKENS_URL + ",".join(chunk), tries=2, timeout=12)
        parsed, perr = _json_body(body, ferr)
        if not isinstance(parsed, list):
            errors.append(perr or ferr or "bad batch")
            continue
        for pair in parsed:
            if isinstance(pair, dict) and pair.get("chainId") == "solana":
                pairs.append(pair)
        time.sleep(0.2)
    return pairs, "; ".join(errors)


def created_ms(pair):
    raw = pair.get("pairCreatedAt")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
        return None
    if raw < 10_000_000_000:
        return raw * 1000
    return raw


def mint_of(pair):
    base = pair.get("baseToken") if isinstance(pair.get("baseToken"), dict) else {}
    return str(base.get("address") or "")


def matches_keyword(pair, keyword):
    """Symbol must match exactly. A longer keyword may also match a word in the name."""
    base = pair.get("baseToken") if isinstance(pair.get("baseToken"), dict) else {}
    sym = str(base.get("symbol") or "").strip()
    name = str(base.get("name") or "").strip()
    kw = str(keyword or "").strip().lstrip("$").lstrip("#")
    if not kw or not (sym or name):
        return False
    if sym.lower() == kw.lower() or name.lower() == kw.lower():
        return True
    if len(kw) < 4:
        return False
    return re.search(r"\b" + re.escape(kw) + r"\b", name, re.I) is not None


def _counts(pair, window):
    tx = pair.get("txns")
    if not isinstance(tx, dict):
        return None
    block = tx.get(window)
    if not isinstance(block, dict) or "buys" not in block or "sells" not in block:
        return None
    try:
        return int(block["buys"]), int(block["sells"])
    except (TypeError, ValueError):
        return None


def _liq(pair):
    liq = pair.get("liquidity")
    if not isinstance(liq, dict) or "usd" not in liq or liq.get("usd") is None:
        return None
    try:
        return float(liq["usd"])
    except (TypeError, ValueError):
        return None


def _price_change(pair, key):
    pc = pair.get("priceChange")
    if not isinstance(pc, dict) or pc.get(key) is None:
        return None
    try:
        return float(pc[key])
    except (TypeError, ValueError):
        return None


def repump_gate_reason(pair, keyword):
    """Older coin that matches this post. Creation time is not a reject.

    Buys must be at least sells on 5m and 1h. A missing price, liquidity, or
    trade count rejects. Drop-from-high and the 5m spike still reject.
    Holder, insider, bundle, authority, LP and RugCheck checks happen later.
    """
    if pair.get("chainId") != "solana":
        return "not solana"
    if not matches_keyword(pair, keyword):
        return "name mismatch"
    mint = mint_of(pair)
    if not mint:
        return "no mint"
    if mint in IGNORE_MINTS:
        return "quote asset"
    quote = ""
    q = pair.get("quoteToken")
    if isinstance(q, dict):
        quote = str(q.get("address") or "")
    if quote not in QUOTES:
        return "odd quote token"
    liq = _liq(pair)
    if liq is None:
        return "liquidity missing"
    if liq < LIQ_MIN:
        return f"liq ${liq:,.0f} < ${LIQ_MIN:,}"
    m5 = _counts(pair, "m5")
    h1 = _counts(pair, "h1")
    if m5 is None or h1 is None:
        return "buy/sell counts missing"
    if m5[0] < m5[1]:
        return f"5m sells ahead ({m5[0]} buys / {m5[1]} sells)"
    if h1[0] < h1[1]:
        return f"1h sells ahead ({h1[0]} buys / {h1[1]} sells)"
    chg = _price_change(pair, "m5")
    if chg is None:
        return "5m price missing"
    if chg <= -DROP_MAX:
        return f"dropped {chg:.0f}% in 5m"
    if chg >= M5_SPIKE_MAX:
        return f"5m spike {chg:+.0f}%"
    h1_chg = _price_change(pair, "h1")
    if h1_chg is not None and h1_chg <= -DROP_MAX:
        return f"down {h1_chg:.0f}% vs 1h ago (dumping)"
    return None


def gate_reason(pair, keyword, posted_at):
    """None when the pair is worth a safety check. A string is why it was skipped.

    Missing liquidity, trade counts, or a create time is a reject, not a pass.
    """
    if pair.get("chainId") != "solana":
        return "not solana"
    if not matches_keyword(pair, keyword):
        return "name mismatch"
    mint = mint_of(pair)
    if not mint:
        return "no mint"
    if mint in IGNORE_MINTS:
        return "quote asset"
    quote = ""
    q = pair.get("quoteToken")
    if isinstance(q, dict):
        quote = str(q.get("address") or "")
    if quote not in QUOTES:
        return "odd quote token"
    created = created_ms(pair)
    if created is None or not isinstance(posted_at, (int, float)):
        return "pair age missing"
    if created < (posted_at - BEFORE_POST_SEC) * 1000:
        return "created before the post"
    liq = _liq(pair)
    if liq is None:
        return "liquidity missing"
    if liq < LIQ_MIN:
        return f"liq ${liq:,.0f} < ${LIQ_MIN:,}"
    m5 = _counts(pair, "m5")
    h1 = _counts(pair, "h1")
    if m5 is None or h1 is None:
        return "buy/sell counts missing"
    if m5[0] <= m5[1]:
        return f"5m sells ahead ({m5[0]} buys / {m5[1]} sells)"
    if h1[0] <= h1[1]:
        return f"1h sells ahead ({h1[0]} buys / {h1[1]} sells)"
    return None


def pair_metrics(pair):
    """Numbers for the alert card."""
    base = pair.get("baseToken") if isinstance(pair.get("baseToken"), dict) else {}
    created = created_ms(pair)
    age_min = None
    if created:
        age_min = max(0.0, (time.time() * 1000 - created) / 60000)
    mc = pair.get("marketCap")
    if mc is None:
        mc = pair.get("fdv")
    try:
        mc_n = float(mc) if mc is not None else None
    except (TypeError, ValueError):
        mc_n = None
    m5 = _counts(pair, "m5") or (None, None)
    h1 = _counts(pair, "h1") or (None, None)
    info = pair.get("info") if isinstance(pair.get("info"), dict) else {}
    image = str(info.get("imageUrl") or "")
    if not image.startswith("https://"):
        image = ""
    url = pair.get("url") or ""
    if not (isinstance(url, str) and url.startswith("https://")):
        addr = pair.get("pairAddress")
        url = f"https://dexscreener.com/solana/{addr}" if addr else ""
    return {
        "ca": mint_of(pair),
        "name": str(base.get("name") or "?"),
        "sym": str(base.get("symbol") or "?"),
        "mc": mc_n,
        "liq": _liq(pair),
        "age_min": age_min,
        "m5_buys": m5[0],
        "m5_sells": m5[1],
        "h1_buys": h1[0],
        "h1_sells": h1[1],
        "url": url,
        "image": image,
        "pair": pair.get("pairAddress"),
    }

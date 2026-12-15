#!/usr/bin/env python3
"""Morning pulse for the free channel. Skips any section whose API fails."""
import os
import time

import requests

import links

UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
SESSION = requests.Session()
SESSION.headers.update(UA)
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def redact(s, token):
    return s.replace(token, "***") if token else s


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def get_json(url, timeout=12, params=None):
    try:
        r = SESSION.get(url, timeout=timeout, params=params)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        return r.json(), None
    except requests.RequestException as e:
        return None, type(e).__name__
    except ValueError:
        return None, "bad json"


def fmt_price(x):
    if x >= 1000:
        return f"${x:,.0f}"
    if x >= 1:
        return f"${x:,.2f}"
    return f"${x:.4f}"


def fetch_prices():
    data, err = get_json(
        "https://api.coingecko.com/api/v3/simple/price",
        params={"ids": "solana,bitcoin", "vs_currencies": "usd"},
    )
    if not isinstance(data, dict):
        log("prices failed:", err)
        return None
    out = {}
    sol = num((data.get("solana") or {}).get("usd"))
    btc = num((data.get("bitcoin") or {}).get("usd"))
    if sol is not None:
        out["sol"] = sol
    if btc is not None:
        out["btc"] = btc
    return out or None


def fetch_fng():
    data, err = get_json("https://api.alternative.me/fng/", params={"limit": 1})
    if not isinstance(data, dict):
        log("fear and greed failed:", err)
        return None
    rows = data.get("data") or []
    if not rows or not isinstance(rows[0], dict):
        return None
    value = rows[0].get("value")
    label = rows[0].get("value_classification")
    if num(value) is None or not label:
        return None
    return {"value": str(value), "label": str(label)}


def fetch_trending():
    """DexScreener publishes no trending-rank feed. Use most-boosted Solana tokens.

    Never call token-boosts/latest/v1 (it hangs). top/v1 is a different route.
    """
    data, err = get_json("https://api.dexscreener.com/token-boosts/top/v1")
    if not isinstance(data, list):
        log("boost list failed:", err)
        return None
    cas = []
    for row in data:
        if not isinstance(row, dict) or row.get("chainId") != "solana":
            continue
        ca = row.get("tokenAddress")
        if isinstance(ca, str) and ca not in cas:
            cas.append(ca)
        if len(cas) >= 8:
            break
    if not cas:
        return None
    detail, err = get_json("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(cas))
    if not isinstance(detail, list):
        log("token details failed:", err)
        return None
    best = {}
    for p in detail:
        if not isinstance(p, dict):
            continue
        ca = (p.get("baseToken") or {}).get("address")
        if ca not in cas:
            continue
        mc = num(p.get("marketCap"))
        if mc is None:
            mc = num(p.get("fdv"))
        h24 = num((p.get("priceChange") or {}).get("h24"))
        name = str((p.get("baseToken") or {}).get("name") or "").strip()
        sym = str((p.get("baseToken") or {}).get("symbol") or "").strip().lstrip("$")
        if mc is None or mc <= 0 or h24 is None or not name or not sym:
            continue
        liq = num((p.get("liquidity") or {}).get("usd")) or 0
        if ca not in best or liq > best[ca]["liq"]:
            best[ca] = {"name": name, "sym": sym, "mc": mc, "h24": h24, "liq": liq}
    out = [best[ca] for ca in cas if ca in best][:5]
    return out or None


def build_message(prices, fng, tokens):
    lines = ["📊 Morning pulse", ""]
    any_section = False
    if prices:
        if prices.get("sol") is not None:
            lines.append(f"SOL {fmt_price(prices['sol'])}")
            any_section = True
        if prices.get("btc") is not None:
            lines.append(f"BTC {fmt_price(prices['btc'])}")
            any_section = True
        if any_section:
            lines.append("")
    if fng:
        lines.append(f"Fear & Greed: {fng['value']} ({fng['label']})")
        lines.append("")
        any_section = True
    if tokens:
        lines.append("Most boosted on DexScreener (Solana)")
        for i, t in enumerate(tokens, 1):
            lines.append(
                f"{i}. {t['name']} (${t['sym']}) — MC {links.fmt_money(t['mc'])}, 24h {t['h24']:+.0f}%"
            )
        lines.append("")
        any_section = True
    if not any_section:
        return None
    lines.append("Trending, not calls. NFA.")
    lines.append(links.join_cta())
    lines.append(links.trade_line())
    return "\n".join(lines)


def post_message(token, text):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    err = "no response"
    for _ in range(3):
        try:
            r = SESSION.post(url, json={
                "chat_id": links.FREE_CHAT_ID,
                "text": text,
                "disable_web_page_preview": True,
            }, timeout=20)
            if r.status_code == 429:
                time.sleep(3)
                err = "HTTP 429"
                continue
            if r.status_code == 200 and r.json().get("ok"):
                return True, "sent"
            return False, f"Telegram HTTP {r.status_code}: {redact(r.text[:150], token)}"
        except requests.RequestException:
            err = "RequestException"
            time.sleep(2)
    return False, f"Telegram error: {err}"


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        log("TELEGRAM_BOT_TOKEN is not set (add it as a repo secret).")
        return 1
    text = build_message(fetch_prices(), fetch_fng(), fetch_trending())
    if not text:
        log("no sections available; nothing posted")
        return 0
    # Channel posts are coin cards only. The pulse is a market roundup, so it stays in the log.
    log("morning digest not posted: Telegram only gets a coin card")
    log(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

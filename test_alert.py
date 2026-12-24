#!/usr/bin/env python3
"""Send one radar card for a mint. Does not write state.json or stats.

    python test_alert.py <mint> [--chat <id>]

Uses the same card and keyboard as the scanner. The caption header is prefixed
with "🧪 TEST ALERT — not a call". Hold time and "Long term: NN% confident"
stay on the card. TELEGRAM_BOT_TOKEN is read from the environment and never printed.
"""
import argparse
import os
import sys
import time

import links
import scanner

TEST_PREFIX = "🧪 TEST ALERT — not a call"
DEFAULT_CHAT = "-1006049348166"


def metrics_from_pair(ca, pair):
    """Same fields the scanner card reads off a DexScreener pair."""
    now_ms = time.time() * 1000
    created = pair.get("pairCreatedAt")
    age = (now_ms - created) / 60000 if isinstance(created, (int, float)) and not isinstance(created, bool) else None
    pc = pair.get("priceChange") or {}
    tx = pair.get("txns") or {}
    h1 = tx.get("h1") or {}
    m5 = tx.get("m5") or {}
    image = str(((pair.get("info") or {}).get("imageUrl")) or "")
    if not image.startswith("https://"):
        image = ""
    price = scanner.num(pair.get("priceUsd"), None)
    return dict(
        ca=ca,
        name=(pair.get("baseToken") or {}).get("name") or "?",
        sym=(pair.get("baseToken") or {}).get("symbol") or "?",
        chain=pair.get("chainId") or "solana",
        mc=scanner.num(pair.get("marketCap") or pair.get("fdv")),
        liq=scanner.num((pair.get("liquidity") or {}).get("usd")),
        age_min=age,
        m5=scanner.num(pc.get("m5")),
        h1=scanner.num(pc.get("h1")),
        b1=scanner.num(h1.get("buys")),
        s1=scanner.num(h1.get("sells")),
        b5=scanner.num(m5.get("buys")),
        s5=scanner.num(m5.get("sells")),
        vol1h=scanner.num((pair.get("volume") or {}).get("h1")),
        c1=scanner.present_num(pc.get("h1")),
        c5=scanner.present_num(pc.get("m5")),
        v1=scanner.present_num((pair.get("volume") or {}).get("h1")),
        pair=pair.get("pairAddress"),
        dex=pair.get("dexId"),
        url=pair.get("url") or "",
        quote=(pair.get("quoteToken") or {}).get("address"),
        price=price if price else None,
        image=image,
        source="fresh",
    )


def build(ca, pair, info):
    """Scanner card, with the test header in front. Hold time and long-term stay."""
    text, preview = scanner._card(metrics_from_pair(ca, pair), info or {})
    if "minute" not in text:
        raise RuntimeError("card is missing the hold time")
    if not any(line.startswith("Long term:") for line in text.splitlines()):
        raise RuntimeError("card is missing the long-term line")
    measured = (
        isinstance((info or {}).get("top10"), (int, float))
        and not isinstance((info or {}).get("top10"), bool)
        and isinstance((info or {}).get("insiders"), (int, float))
        and not isinstance((info or {}).get("insiders"), bool)
    )
    if measured and "% confident" not in text:
        raise RuntimeError("card is missing Long term: NN% confident")
    return TEST_PREFIX + "\n" + text, preview


def main(argv=None):
    parser = argparse.ArgumentParser(description="Send one test radar card. Does not write state.")
    parser.add_argument("mint")
    parser.add_argument("--chat", default=DEFAULT_CHAT)
    args = parser.parse_args(argv)
    mint = (args.mint or "").strip()
    if not links._mint(mint):
        print("mint must be a Solana address", file=sys.stderr)
        return 1
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("TELEGRAM_BOT_TOKEN is not set", file=sys.stderr)
        return 1
    pairs = scanner.fetch_pairs([mint])
    pair = pairs.get(mint)
    if not pair:
        print("DexScreener has no pair for that mint", file=sys.stderr)
        return 1
    metrics = metrics_from_pair(mint, pair)
    _verdict, why, info = scanner.rug_analyze(mint, age_min=metrics.get("age_min"))
    if not isinstance(info, dict):
        info = {}
    if not info:
        print("RugCheck:", why)
    try:
        text, preview = build(mint, pair, info)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    keyboard = links.vip_keyboard(mint, pair.get("url") or "")
    photo = metrics.get("image") or None
    ok, msg = scanner.post_telegram(text, token, args.chat, keyboard, photo, None, preview)
    # msg is already redacted. Do not print the token or the request URL.
    print(msg)
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

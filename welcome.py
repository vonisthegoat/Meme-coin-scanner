#!/usr/bin/env python3
"""Send and pin one welcome message in the free channel and in VIP. Manual only."""
import os
import time

import requests

import links

SESSION = requests.Session()
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def redact(s, token):
    return s.replace(token, "***") if token else s


def free_welcome():
    return "\n".join([
        "Welcome to Meme Coin Lounge (free) 📊",
        "",
        "What this channel posts:",
        "• Morning pulse, every day around 8 AM Chicago: SOL, BTC, Fear & Greed, and Solana coins that are moving. Trending, not calls.",
        "• Locked VIP teasers when members get a new call. The coin stays hidden here.",
        "• A reveal when that call hits 2x, with the chart.",
        "• Wins clips of VIP calls that ran.",
        "• A weekly scoreboard of the top wins.",
        "",
        "Why VIP is better: calls the moment they're found, 2x and 3x alerts, dump warnings, and buy buttons on every alert.",
        "",
        links.join_cta(),
        links.trade_line(),
        "",
        f"Track record: {links.PAGES_URL}",
    ])


def vip_welcome():
    return "\n".join([
        "Welcome to Meme Coin Lounge VIP 👑",
        "",
        "How to read an alert:",
        "Each alert says to buy with only half your money. Size small.",
        "Hold time on each alert is about 15–30 minutes.",
        "The confidence line is a score from the numbers. Higher is steadier. Lower is a quick trade.",
        "",
        "🚀 2x and 🚀 3x mean the market cap reached 2× or 3× the call. Each is sent once.",
        "⚠️ means the coin is down 50% from its high since the call. Take profit or get out.",
        "",
        "Buttons: Buy on Phantom, Trade on Axiom, and Trade on FOMO are each their own row. Chart and RugCheck sit together under those.",
        "",
        links.trade_line(),
        "",
        "NFA, never risk more than you can lose.",
    ])


def free_keyboard():
    return {"inline_keyboard": [
        [{"text": "Free 24h VIP trial", "url": links.TRIAL_START_URL}],
        [{"text": "Join VIP 👑", "url": links.VIP_JOIN_URL}],
        [{"text": "👻 Buy on Phantom", "url": links.phantom_url()}],
        [{"text": "⚡ Trade on Axiom", "url": links.axiom_url()}],
        [{"text": "🚀 Trade on FOMO", "url": links.fomo_url()}],
        [{"text": "Track record", "url": links.PAGES_URL}],
    ]}


def vip_keyboard():
    return {"inline_keyboard": [
        [{"text": "👻 Buy on Phantom", "url": links.phantom_url()}],
        [{"text": "⚡ Trade on Axiom", "url": links.axiom_url()}],
        [{"text": "🚀 Trade on FOMO", "url": links.fomo_url()}],
    ]}


def _api(token, method, payload):
    url = f"https://api.telegram.org/bot{token}/{method}"
    err = "no response"
    for _ in range(3):
        try:
            r = SESSION.post(url, json=payload, timeout=20)
            if r.status_code == 429:
                time.sleep(3)
                err = "HTTP 429"
                continue
            try:
                body = r.json()
            except ValueError:
                body = {}
            if r.status_code == 200 and body.get("ok"):
                return True, "ok", body.get("result") or {}
            return False, f"Telegram HTTP {r.status_code}: {redact(r.text[:150], token)}", {}
        except requests.RequestException:
            err = "RequestException"
            time.sleep(2)
    return False, f"Telegram error: {err}", {}


def send_and_pin(token, chat_id, text, reply_markup):
    ok, msg, result = _api(token, "sendMessage", {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
        "reply_markup": reply_markup,
    })
    if not ok:
        return False, msg
    message_id = result.get("message_id")
    if not message_id:
        return False, "no message id"
    ok, msg, _ = _api(token, "pinChatMessage", {
        "chat_id": chat_id,
        "message_id": message_id,
        "disable_notification": True,
    })
    return ok, "pinned" if ok else msg


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        log("TELEGRAM_BOT_TOKEN is not set (add it as a repo secret).")
        return 1
    vip_chat = links.vip_chat_id()
    if not vip_chat:
        log("TELEGRAM_CHAT_ID is not set (repository variable or secret).")
        return 1
    failed = False
    for name, chat, text, kb in (
        ("free", links.FREE_CHAT_ID, free_welcome(), free_keyboard()),
        ("vip", vip_chat, vip_welcome(), vip_keyboard()),
    ):
        ok, msg = send_and_pin(token, chat, text, kb)
        log(f"{name}:", msg)
        if not ok:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

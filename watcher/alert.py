"""VIP messages. The bot token is never printed."""
import html
import json
import os
import time

import requests

from net import SESSION, redact

CRYPTO_TAG = "🚨 ELON/TRUMP CRYPTO POST"
COIN_TAG = "🗣️ ELON/TRUMP POST PLAY — small size, high risk"
DEFAULT_CHAT = "-1006049348166"
NFA = "Not financial advice, DYOR."


def chat_id():
    return os.environ.get("TELEGRAM_CHAT_ID", "").strip() or DEFAULT_CHAT


def _token():
    return os.environ.get("TELEGRAM_BOT_TOKEN", "")


def esc(text):
    return html.escape(str(text or ""), quote=False)


def safe_href(url):
    if not isinstance(url, str):
        return ""
    url = url.strip()
    if not url.startswith("https://") or any(c in url for c in ' "<>'):
        return ""
    return html.escape(url, quote=True)


def fmt_money(value):
    if not isinstance(value, (int, float)):
        return "unknown"
    if value < 1000:
        return f"${value:,.0f}"
    if value < 1_000_000:
        return f"${value / 1000:,.0f}K"
    return f"${value / 1e6:,.2f}M"


def fmt_age(mins):
    if not isinstance(mins, (int, float)):
        return "unknown"
    if mins < 120:
        return f"{mins:.0f} min"
    if mins < 2880:
        return f"{mins / 60:.1f} hours"
    return f"{mins / 1440:.1f} days"


def _short(text, limit=160):
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1] + "…"


def _link_line(url):
    href = safe_href(url)
    if href:
        return f'<a href="{href}">View post</a>'
    if url:
        return esc(url)
    return ""


def build_crypto(watch, limit=4000):
    """Who, the post text (trimmed when it is huge), the time, and the link."""
    from sources import iso_time
    header = (
        f"<b>{CRYPTO_TAG}</b>\n\n"
        f"<b>{esc(watch.get('who'))}</b>\n"
        f"{esc(iso_time(watch.get('posted_at')))}\n\n"
    )
    link = _link_line(watch.get("url"))
    tail = f"\n\n{link}" if link else ""
    room = max(80, limit - len(header) - len(tail) - 1)
    body = esc(watch.get("text") or "")
    if len(body) > room:
        body = body[: room - 1] + "…"
    return header + body + tail


def safety_mark(info):
    """✅ when the measured numbers sit comfortably under the hard caps, else ⚠️."""
    info = info or {}

    def hot(key, ceiling):
        val = info.get(key)
        return isinstance(val, (int, float)) and val > ceiling

    warn = (
        hot("top_wallet", 3) or hot("top10", 15) or hot("creator_pct", 2)
        or hot("insiders", 5) or hot("rpc_top", 3) or hot("rpc_top10", 15)
    )
    bundle = str(info.get("bundle") or "")
    if "bundle (" in bundle:
        warn = True
    return "⚠️" if warn else "✅"


def safety_lines(info):
    info = info or {}
    bundle = info.get("bundle") or "unknown"
    lp = info.get("lp") or "unknown"
    if info.get("mint_off") and info.get("freeze_off"):
        auth = "Mint/freeze: off"
    else:
        auth = "Mint/freeze: ON"
    score = info.get("score")
    rug = f"RugCheck: {score:g}" if isinstance(score, (int, float)) else "RugCheck: unknown"
    return [
        f"Dev: {info.get('creator_pct', 0):.1f}%",
        f"Insiders: {info.get('insiders', 0):.1f}%",
        f"Bundle: {esc(bundle)}",
        f"Biggest wallet: {info.get('top_wallet', 0):.1f}%",
        f"Top 10: {info.get('top10', 0):.1f}%",
        f"RPC largest: {info.get('rpc_top', 0):.1f}%",
        f"RPC top 10: {info.get('rpc_top10', 0):.1f}%",
        auth,
        f"LP: {esc(lp)}",
        rug,
    ]


def build_coin(watch, metrics, info, keyword):
    mark = safety_mark(info)
    sym = esc(str(metrics.get("sym") or "?").lstrip("$"))
    buys = (
        f"Buys: 5m {metrics.get('m5_buys')}&gt;{metrics.get('m5_sells')}"
        f" · 1h {metrics.get('h1_buys')}&gt;{metrics.get('h1_sells')}"
    )
    lines = [
        f"<b>{COIN_TAG}</b>",
        "",
        f"<b>{esc(watch.get('who'))}</b>: {esc(_short(watch.get('text')))}",
        _link_line(watch.get("url")),
        "",
        f"🪙 <b>{esc(metrics.get('name'))}</b> (${sym})",
        "CA (tap to copy)",
        f"<code>{esc(metrics.get('ca'))}</code>",
        "",
        f"Matched keyword: {esc(keyword)}",
        f"MC: {fmt_money(metrics.get('mc'))} | Liquidity: {fmt_money(metrics.get('liq'))} | Age: {fmt_age(metrics.get('age_min'))}",
        buys,
        "",
        f"🛡️ <b>Safety</b> {mark}",
        *safety_lines(info),
        "",
        NFA,
    ]
    return "\n".join(line for line in lines if line is not None)


def _fallback_rows(ca, chart_url):
    rows = [
        [{"text": "🚀 FOMO • BUY HERE", "url": "https://fomo.family/r/d2op", "style": "success"}],
        [{"text": "⚡ AXIOM • BUY HERE", "url": "https://axiom.trade/@d2op", "style": "success"}],
        [{"text": "💊 Pump", "url": f"https://pump.fun/coin/{ca}"}],
    ]
    if isinstance(chart_url, str) and chart_url.startswith("https://"):
        rows.append([{"text": "📊 Chart", "url": chart_url}])
    return rows


def coin_keyboard(ca, chart_url, post_url):
    """Scanner buy buttons, plus Pump. Chart and the post link when we have them."""
    rows = []
    try:
        import sys
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if root not in sys.path:
            sys.path.insert(0, root)
        import links
        rows = (links.vip_keyboard(ca, chart_url, post_url) or {}).get("inline_keyboard") or []
    except Exception:
        rows = _fallback_rows(ca, chart_url)
    pump = {"text": "💊 Pump", "url": f"https://pump.fun/coin/{ca}"}
    if any("pump.fun/coin/" in str(btn.get("url") or "") for row in rows for btn in row):
        return {"inline_keyboard": rows}
    out = []
    placed = False
    for row in rows:
        texts = " ".join(str(btn.get("text") or "") for btn in row if isinstance(btn, dict))
        if not placed and ("Chart" in texts or "RugCheck" in texts):
            out.append([pump])
            placed = True
        out.append(row)
    if not placed:
        out.append([pump])
    return {"inline_keyboard": out}


def _strip(markup, key):
    rows = []
    for row in (markup or {}).get("inline_keyboard") or []:
        rows.append([
            {k: v for k, v in btn.items() if k != key}
            for btn in row if isinstance(btn, dict)
        ])
    return {"inline_keyboard": rows}


def _has(markup, key):
    for row in (markup or {}).get("inline_keyboard") or []:
        for btn in row:
            if isinstance(btn, dict) and btn.get(key):
                return True
    return False


def _post(token, method, payload=None, data=None, files=None):
    """POST to Telegram. The exception text is not logged: it contains the URL."""
    url = f"https://api.telegram.org/bot{token}/{method}"
    err = "no response"
    for attempt in range(3):
        try:
            if files:
                r = SESSION.post(url, data=data, files=files, timeout=20)
            else:
                r = SESSION.post(url, json=payload, timeout=20)
        except requests.RequestException:
            err = "RequestException"
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
            break
        if r.status_code == 429:
            err = "HTTP 429"
            if attempt < 2:
                time.sleep(2)
                continue
            break
        if r.status_code == 200:
            try:
                ok = bool(r.json().get("ok"))
            except ValueError:
                ok = False
            if ok:
                return True, "sent"
        note = redact(r.text[:160])
        return False, f"Telegram HTTP {r.status_code}: {note}"
    return False, f"Telegram error: {err}"


def _send_markup(send, markup):
    ok, msg = send(markup)
    if ok:
        return ok, msg
    if markup and "HTTP 400" in (msg or "") and _has(markup, "style"):
        ok, msg = send(_strip(markup, "style"))
        if ok:
            return ok, msg
    if markup and "HTTP 400" in (msg or "") and _has(markup, "icon_custom_emoji_id"):
        return send(_strip(markup, "icon_custom_emoji_id"))
    return ok, msg


def deliver(text, live, image_url="", image_path="", keyboard=None):
    """Send, or print when this is a dry run. Returns True when Telegram accepted it."""
    if not live:
        print("\n----- DRY RUN: would post to Telegram -----")
        print(text)
        if image_path:
            print("image: card file")
        elif image_url:
            print("image:", image_url)
        if keyboard:
            print("buttons:", json.dumps(keyboard))
        print("-------------------------------------------\n")
        return True
    token = _token()
    if not token:
        print("[watcher] TELEGRAM_BOT_TOKEN is not set")
        return False
    chat = chat_id()
    photo_bytes = b""
    if image_path and os.path.exists(image_path):
        try:
            with open(image_path, "rb") as handle:
                photo_bytes = handle.read()
        except OSError:
            photo_bytes = b""
    caption = text if len(text) <= 1024 else text[:1020] + "…"

    def send_text(markup):
        payload = {
            "chat_id": chat,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if markup:
            payload["reply_markup"] = markup
        return _post(token, "sendMessage", payload=payload)

    def send_photo_url(markup):
        payload = {"chat_id": chat, "photo": image_url, "caption": caption, "parse_mode": "HTML"}
        if markup:
            payload["reply_markup"] = markup
        return _post(token, "sendPhoto", payload=payload)

    def send_photo_file(markup):
        data = {"chat_id": str(chat), "caption": caption, "parse_mode": "HTML"}
        if markup:
            data["reply_markup"] = json.dumps(markup)
        files = {"photo": ("alert.png", photo_bytes, "image/png")}
        return _post(token, "sendPhoto", data=data, files=files)

    if photo_bytes:
        ok, msg = _send_markup(send_photo_file, keyboard)
        if ok:
            return True
        print("[watcher] image file failed, sending text:", redact(msg))
    if isinstance(image_url, str) and image_url.startswith("https://") and len(caption) <= 1024:
        ok, msg = _send_markup(send_photo_url, keyboard)
        if ok:
            return True
        print("[watcher] image url failed, sending text:", redact(msg))
    ok, msg = _send_markup(send_text, keyboard)
    if not ok:
        print("[watcher] telegram failed:", redact(msg))
    return ok

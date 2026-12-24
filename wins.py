#!/usr/bin/env python3
"""Daily VIP wins recap for the free Telegram channel. No AI, no paid APIs.

Reads VIP calls recorded in state.json, keeps coins from the last 24h that are
up at least +50% from the call market cap (3 max, best first), builds a short
vertical clip for each, and posts it to @MemeCoinLoungeFree. Posts nothing when
none qualify. Never posts a loser and never fills in a number the APIs did not
return.

Env vars:
  TELEGRAM_BOT_TOKEN  GitHub Actions secret; never printed or written
  WINS_CTA            optional extra caption line (a channel link). Empty = no link
  STATE_PATH          optional, default state.json next to this file
"""
import json
import os
import subprocess
import tempfile
import time
from datetime import datetime, timezone

import requests

import links
import templates
from PIL import Image, ImageDraw, ImageFont

MIN_GAIN_PCT = 50.0
MAX_WINS = 3
WINDOW_SECONDS = 24 * 3600
RECAP_KEEP_DAYS = 14
OHLCV_MAX_MULTIPLE = 1000.0  # above this, gecko price units do not match DexScreener
FREE_CHAT_ID = "@MemeCoinLoungeFree"

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
GECKO_HEADERS = {"Accept": "application/json;version=20230302", "User-Agent": UA["User-Agent"]}

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get("STATE_PATH") or os.path.join(HERE, "state.json")

W, H = 1080, 1920
FPS = 24
DURATION = 7.0
FRAMES = int(FPS * DURATION)  # 168 frames, 7.0s

BG = (8, 9, 14)
GOLD = (232, 197, 71)
CREAM = (245, 240, 230)
MUTED = (186, 176, 150)
CARD = (16, 17, 26)

FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"

T0 = time.time()
SESSION = requests.Session()
SESSION.headers.update(UA)
_FONTS = {}
_CROWN = {}


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def redact(s, token):
    return s.replace(token, "***") if token else s


def num(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def fmt_money(x):
    return f"${x / 1000:,.0f}K" if x < 1_000_000 else f"${x / 1e6:,.2f}M"


def clean_label(s, fallback):
    text = " ".join(str(s or "").replace("\n", " ").split())
    return text or fallback


# ------------------------------------------------------------------ HTTP
def get_json(url, timeout=12, tries=3, params=None, headers=None):
    """GET with timeout and backoff. Returns (data, error_string)."""
    err = None
    for i in range(tries):
        try:
            r = SESSION.get(url, timeout=timeout, params=params, headers=headers)
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                if i < tries - 1:
                    time.sleep(1.5 * (2 ** i))
                    continue
                break
            if r.status_code != 200:
                return None, f"HTTP {r.status_code}"
            return r.json(), None
        except requests.RequestException as e:
            err = type(e).__name__
            if i < tries - 1:
                time.sleep(1.0 * (i + 1))
        except ValueError:
            return None, "bad json"
    return None, err


# ------------------------------------------------------------------ state
def load_state():
    try:
        with open(STATE_PATH) as f:
            s = json.load(f)
        if not isinstance(s, dict):
            s = {}
    except (OSError, ValueError):
        s = {}
    if not isinstance(s.get("alerted"), dict):
        s["alerted"] = {}
    if not isinstance(s.get("checked"), dict):
        s["checked"] = {}
    if not isinstance(s.get("recapped"), dict):
        s["recapped"] = {}
    return s


def save_state(s):
    now = time.time()
    kept = {}
    for k, v in (s.get("recapped") or {}).items():
        if not isinstance(v, dict):
            continue
        ts = num(v.get("ts"), 0) or 0
        if now - ts < RECAP_KEEP_DAYS * 86400:
            kept[k] = v
    s["recapped"] = kept
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1, sort_keys=True)
    os.replace(tmp, STATE_PATH)


def call_timestamp(rec):
    ts = rec.get("ts")
    if isinstance(ts, (int, float)):
        return float(ts)
    raw = rec.get("called_at")
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def recent_calls(state, now=None):
    """VIP posts from the last 24h that have not already been recapped."""
    now = time.time() if now is None else now
    recapped = state.get("recapped") or {}
    out = []
    for ca, rec in (state.get("alerted") or {}).items():
        if not isinstance(rec, dict) or ca in recapped:
            continue
        ts = call_timestamp(rec)
        mc = num(rec.get("mc"))
        if ts is None or mc is None or mc <= 0:
            continue
        age = now - ts
        if age < 0 or age > WINDOW_SECONDS:
            continue
        sym = clean_label(rec.get("sym"), "").lstrip("$")
        if not sym:
            continue
        name = clean_label(rec.get("name"), sym)
        out.append({
            "ca": ca,
            "sym": sym,
            "name": name,
            "call_mc": mc,
            "ts": ts,
            "called_at": rec.get("called_at"),
            "chain": rec.get("chain") or ("bsc" if str(ca).startswith("0x") else "solana"),
        })
    return out


# ------------------------------------------------------------------ market data
def best_pair(pairs, ca):
    best = None
    best_key = None
    for p in pairs or []:
        if not isinstance(p, dict):
            continue
        addr = (p.get("baseToken") or {}).get("address")
        if str(addr or "").lower() != str(ca or "").lower():
            continue
        liq = num((p.get("liquidity") or {}).get("usd"), 0.0) or 0.0
        quote = (p.get("quoteToken") or {}).get("address")
        key = (quote in (SOL_MINT, USDC_MINT), liq)
        if best is None or key > best_key:
            best, best_key = p, key
    return best


def fetch_current(cas, chains=None):
    """DexScreener market cap and price for each mint. Missing coins are omitted."""
    found = {}
    chains = chains or {}
    grouped = {}
    for ca in cas:
        chain = str(chains.get(ca) or "").lower()
        if chain not in ("solana", "bsc", "base", "ink"):
            chain = "bsc" if str(ca).startswith("0x") else "solana"
        grouped.setdefault(chain, []).append(ca)
    for chain, group in grouped.items():
        for i in range(0, len(group), 30):
            chunk = group[i:i + 30]
            d, err = get_json("https://api.dexscreener.com/tokens/v1/" + chain + "/" + ",".join(chunk))
            if not isinstance(d, list):
                log("dexscreener batch failed:", err)
                continue
            for ca in chunk:
                p = best_pair(d, ca)
                if not p:
                    continue
                mc = num(p.get("marketCap"))
                if mc is None:
                    mc = num(p.get("fdv"))
                price = num(p.get("priceUsd"))
                if mc is None or mc <= 0:
                    continue
                found[ca] = {
                    "current_mc": mc,
                    "price": price,
                    "pair": p.get("pairAddress"),
                    "chain": chain,
                }
            time.sleep(0.3)
    return found


def peak_price_since(candles, call_ts, aggregate_s=300):
    """Highest high among candles that overlap the window after the call."""
    highs = []
    for c in candles or []:
        if not isinstance(c, (list, tuple)) or len(c) < 3:
            continue
        ts = num(c[0])
        high = num(c[2])
        if ts is None or high is None or high <= 0:
            continue
        if ts + aggregate_s < call_ts:
            continue
        highs.append(high)
    return max(highs) if highs else None


def scale_peak_mc(current_mc, current_price, peak_price):
    """Scale the DexScreener MC by the gecko high/current price ratio.

    Returns None when the inputs are missing or the ratio is too large to be
    the same USD price (a bad pool match). Caller then keeps the current MC.
    """
    if current_mc is None or current_mc <= 0:
        return None
    if current_price is None or current_price <= 0:
        return None
    if peak_price is None or peak_price <= 0:
        return None
    if peak_price / current_price > OHLCV_MAX_MULTIPLE:
        return None
    return current_mc * (peak_price / current_price)


def fetch_peak_mc(pair, call_ts, current_mc, current_price, chain="solana"):
    if not pair:
        return None
    network = chain if chain in ("solana", "bsc", "base", "ink") else "solana"
    url = f"https://api.geckoterminal.com/api/v2/networks/{network}/pools/{pair}/ohlcv/minute"
    d, err = get_json(url, params={"aggregate": 5, "limit": 288, "currency": "usd"},
                      headers=GECKO_HEADERS, tries=2)
    if not isinstance(d, dict):
        log("ohlcv unavailable:", err)
        return None
    candles = ((d.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    high = peak_price_since(candles, call_ts, aggregate_s=300)
    scaled = scale_peak_mc(current_mc, current_price, high)
    if high is not None and scaled is None:
        log("ohlcv ignored (price scale does not match DexScreener)")
    return scaled


def qualify(call_mc, current_mc, peak_mc):
    """Gain from the call MC to the best real MC we have. None if it is not a win."""
    if call_mc is None or call_mc <= 0:
        return None
    if current_mc is None or current_mc <= 0:
        return None
    used = current_mc
    if peak_mc is not None and peak_mc > used:
        used = peak_mc
    if used <= call_mc:
        return None
    gain = (used - call_mc) / call_mc * 100.0
    if gain < MIN_GAIN_PCT:
        return None
    return {"gain_pct": gain, "peak_mc": used, "call_mc": call_mc}


def pick_winners(measured):
    winners = [m for m in measured if m.get("gain_pct") is not None and m["gain_pct"] >= MIN_GAIN_PCT]
    winners.sort(key=lambda m: -m["gain_pct"])
    return winners[:MAX_WINS]


def measure_calls(calls):
    """Attach real market caps. Coins with no DexScreener MC are dropped, not guessed."""
    if not calls:
        return []
    current = fetch_current([c["ca"] for c in calls], chains={c["ca"]: c.get("chain") for c in calls})
    measured = []
    for c in calls:
        quote = current.get(c["ca"])
        if not quote:
            log(f"skip {c['sym']}: no DexScreener market cap")
            continue
        peak = fetch_peak_mc(
            quote.get("pair"), c["ts"], quote["current_mc"], quote.get("price"),
            chain=c.get("chain") or quote.get("chain") or "solana",
        )
        time.sleep(0.4)
        result = qualify(c["call_mc"], quote["current_mc"], peak)
        if result is None:
            used = quote["current_mc"]
            if peak is not None and peak > used:
                used = peak
            gain = (used - c["call_mc"]) / c["call_mc"] * 100.0
            log(f"skip {c['sym']}: {gain:+.0f}% from {fmt_money(c['call_mc'])} (need +{MIN_GAIN_PCT:.0f}%)")
            continue
        measured.append({**c, **result, "current_mc": quote["current_mc"]})
    return measured


# ------------------------------------------------------------------ captions
def build_caption(sym, gain_pct, call_mc, cta=""):
    pct = int(round(gain_pct))
    cap = (
        "——— 🚀 MEME COIN LOUNGE RADAR ———\n"
        f"🔥 VIP call yesterday: ${sym} +{pct}% "
        f"(called at {fmt_money(call_mc)} MC). Get the calls early in VIP 👑"
    )
    # Only the fixed VIP invite is appended. A different link in cta is ignored.
    del cta
    cap += "\n" + links.join_cta()
    cap += "\n" + links.trade_line()
    cap += "\n" + templates.FOMO_FEE_NOTE
    return cap


# ------------------------------------------------------------------ clip
def font(size, bold=True):
    key = (size, bold)
    if key not in _FONTS:
        path = FONT_BOLD if bold else FONT_REG
        _FONTS[key] = ImageFont.truetype(path, size)
    return _FONTS[key]


def fit_font(text, size, max_w, bold=True):
    size = int(size)
    while size > 24:
        f = font(size, bold)
        if f.getlength(text) <= max_w:
            return f
        size -= 2
    return font(max(size, 24), bold)


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def ease_out(t, start, end):
    if t <= start:
        return 0.0
    if t >= end:
        return 1.0
    u = (t - start) / (end - start)
    return 1 - (1 - u) ** 3


def crown_image(size):
    size = int(size)
    if size in _CROWN:
        return _CROWN[size]
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    if os.path.exists(EMOJI_FONT):
        try:
            big = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
            d = ImageDraw.Draw(big)
            d.text((20, 8), "👑", font=ImageFont.truetype(EMOJI_FONT, 109), embedded_color=True)
            bbox = big.getbbox()
            if bbox:
                img = big.crop(bbox).resize((size, size), Image.Resampling.LANCZOS)
                _CROWN[size] = img
                return img
        except OSError:
            pass
    d = ImageDraw.Draw(img)
    s = size
    pts = [
        (s * 0.08, s * 0.72),
        (s * 0.08, s * 0.38),
        (s * 0.28, s * 0.52),
        (s * 0.50, s * 0.16),
        (s * 0.72, s * 0.52),
        (s * 0.92, s * 0.38),
        (s * 0.92, s * 0.72),
    ]
    d.polygon(pts, fill=GOLD + (255,))
    d.rectangle((s * 0.08, s * 0.72, s * 0.92, s * 0.84), fill=GOLD + (255,))
    _CROWN[size] = img
    return img


def make_background():
    img = Image.new("RGB", (W, H), BG)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.ellipse((60, 380, 1020, 1320), fill=(212, 168, 52, 28))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 18), fill=GOLD)
    d.rectangle((0, H - 18, W, H), fill=GOLD)
    d.rectangle((0, 0, 12, H), fill=GOLD)
    return img


_BG = None


def background():
    global _BG
    if _BG is None:
        _BG = make_background()
    return _BG.copy()


def draw_center(draw, text, y, fnt, fill):
    draw.text((W / 2, y), text, font=fnt, fill=fill, anchor="mt")


def draw_tagline(img, alpha):
    """End card: 'Meme Coin Lounge 👑 VIP | Early Tweet Calls'."""
    if alpha <= 0:
        return img
    base = img.convert("RGBA")
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    a = int(255 * alpha)
    gold = GOLD + (a,)
    cream = CREAM + (a,)
    fnt = fit_font("Meme Coin Lounge VIP | Early Tweet Calls", 40, 860, bold=True)
    left = "Meme Coin Lounge "
    right = " VIP | Early Tweet Calls"
    crown_px = max(36, fnt.size + 8)
    crown = crown_image(crown_px)
    if alpha < 1:
        crown = crown.copy()
        band = crown.getchannel("A").point(lambda p: int(p * alpha))
        crown.putalpha(band)
    total = fnt.getlength(left) + crown_px + fnt.getlength(right)
    if total <= 960:
        x = (W - total) / 2
        y = 1580
        d.text((x, y), left, font=fnt, fill=cream, anchor="lt")
        cx = x + fnt.getlength(left)
        layer.paste(crown, (int(cx), int(y + fnt.size * 0.05)), crown)
        d.text((cx + crown_px, y), right, font=fnt, fill=cream, anchor="lt")
    else:
        line1_left = "Meme Coin Lounge "
        line1_right = " VIP |"
        line2 = "Early Tweet Calls"
        fnt = fit_font("Meme Coin Lounge VIP", 44, 900, bold=True)
        crown_px = max(40, fnt.size + 6)
        crown = crown_image(crown_px)
        if alpha < 1:
            crown = crown.copy()
            band = crown.getchannel("A").point(lambda p: int(p * alpha))
            crown.putalpha(band)
        total = fnt.getlength(line1_left) + crown_px + fnt.getlength(line1_right)
        x = (W - total) / 2
        y = 1540
        d.text((x, y), line1_left, font=fnt, fill=cream, anchor="lt")
        cx = x + fnt.getlength(line1_left)
        layer.paste(crown, (int(cx), int(y + fnt.size * 0.02)), crown)
        d.text((cx + crown_px, y), line1_right, font=fnt, fill=gold, anchor="lt")
        draw_center(d, line2, y + fnt.size + 28, fnt, cream)
    d.rectangle((390, 1510, 690, 1516), fill=gold)
    return Image.alpha_composite(base, layer).convert("RGB")


def render_frame(winner, t):
    ease = ease_out(t, 0.35, 5.0)
    call_mc = winner["call_mc"]
    peak_mc = winner["peak_mc"]
    shown_mc = call_mc + (peak_mc - call_mc) * ease
    if ease >= 1:
        shown_mc = peak_mc
    final_pct = int(round(winner["gain_pct"]))
    shown_pct = int(round(final_pct * ease))

    img = background()
    d = ImageDraw.Draw(img)
    name = clean_label(winner.get("name"), winner["sym"])
    sym = "$" + clean_label(winner.get("sym"), "?").lstrip("$")

    draw_center(d, "VIP CALL", 300, font(32, bold=True), GOLD)
    draw_center(d, name, 390, fit_font(name, 54, 940), CREAM)
    draw_center(d, sym, 490, fit_font(sym, 120, 960), GOLD)
    called = f"Called in VIP at {fmt_money(call_mc)}"
    draw_center(d, called, 660, fit_font(called, 44, 940), CREAM)

    d.rounded_rectangle((90, 800, 990, 1360), radius=40, fill=CARD, outline=GOLD, width=3)
    draw_center(d, "MARKET CAP", 850, font(28, bold=True), MUTED)
    mc_text = fmt_money(shown_mc)
    draw_center(d, mc_text, 930, fit_font(fmt_money(max(call_mc, peak_mc)), 100, 860), CREAM)
    pct_text = f"+{shown_pct}%"
    draw_center(d, pct_text, 1100, fit_font(f"+{final_pct}%", 130, 860), GOLD)

    bar_left, bar_right = 160, 920
    d.rounded_rectangle((bar_left, 1270, bar_right, 1296), radius=12, fill=(40, 36, 24))
    fill_to = bar_left + (bar_right - bar_left) * ease
    if fill_to > bar_left + 8:
        d.rounded_rectangle((bar_left, 1270, fill_to, 1296), radius=12, fill=GOLD)

    tag_alpha = ease_out(t, 5.15, 6.15)
    return draw_tagline(img, tag_alpha)


def render_clip(winner, out_path):
    if not os.path.exists(FONT_BOLD):
        raise FileNotFoundError(f"missing font {FONT_BOLD}")
    with tempfile.TemporaryDirectory(prefix="wins-frames-") as tmp:
        for i in range(FRAMES):
            frame = render_frame(winner, i / FPS)
            frame.save(os.path.join(tmp, f"frame_{i:04d}.png"))
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-framerate", str(FPS),
            "-i", os.path.join(tmp, "frame_%04d.png"),
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            out_path,
        ]
        proc = subprocess.run(cmd, capture_output=True)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "replace")[-400:]
            raise RuntimeError("ffmpeg failed: " + err)


# ------------------------------------------------------------------ telegram
def post_video(path, caption, token, chat_id, reply_markup=None):
    url = f"https://api.telegram.org/bot{token}/sendVideo"
    err = "no response"
    markup = reply_markup
    dropped_style = False
    for _ in range(4):
        try:
            data = {"chat_id": chat_id, "caption": caption, "supports_streaming": "true"}
            if markup:
                data["reply_markup"] = json.dumps(markup)
            with open(path, "rb") as f:
                r = SESSION.post(
                    url,
                    data=data,
                    files={"video": ("win.mp4", f, "video/mp4")},
                    timeout=90,
                )
            if r.status_code == 400 and markup and links.markup_has_style(markup) and not dropped_style:
                dropped_style = True
                markup = links.without_button_styles(markup)
                err = "HTTP 400"
                continue
            if r.status_code == 429:
                wait = 3
                try:
                    wait = min(int(r.json().get("parameters", {}).get("retry_after", 3)), 20)
                except (ValueError, TypeError, AttributeError):
                    pass
                time.sleep(wait)
                err = "HTTP 429"
                continue
            if r.status_code == 200:
                try:
                    ok = r.json().get("ok")
                except ValueError:
                    ok = False
                if ok:
                    return True, "sent"
            return False, f"Telegram HTTP {r.status_code}: {redact(r.text[:150], token)}"
        except requests.RequestException:
            err = "RequestException"  # the exception text contains the request URL
            time.sleep(2)
    return False, f"Telegram error: {err}"


# ------------------------------------------------------------------ main
def run():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    cta = os.environ.get("WINS_CTA", "")
    if not token:
        log("TELEGRAM_BOT_TOKEN is not set (add it as a repo secret).")
        return 1
    log(f"start | chat={FREE_CHAT_ID} | cta={'set' if str(cta).strip() else 'empty'}")
    state = load_state()
    calls = recent_calls(state)
    log(f"{len(calls)} VIP calls in the last 24h not yet recapped")
    if not calls:
        log("nothing to recap")
        return 0

    measured = measure_calls(calls)
    winners = pick_winners(measured)
    log(f"{len(winners)} coins up at least +{MIN_GAIN_PCT:.0f}%")
    if not winners:
        log("no posts")
        return 0

    posted = 0
    for w in winners:
        caption = build_caption(w["sym"], w["gain_pct"], w["call_mc"], cta)
        log(f"clip {w['sym']}: {fmt_money(w['call_mc'])} -> {fmt_money(w['peak_mc'])} ({w['gain_pct']:+.0f}%)")
        fd, path = tempfile.mkstemp(suffix=".mp4", prefix="win-")
        os.close(fd)
        try:
            render_clip(w, path)
            ok, msg = post_video(
                path, caption, token, FREE_CHAT_ID,
                links.trade_keyboard(w["ca"], include_share=True, chain=w.get("chain")),
            )
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        log(f"post {w['sym']}: {msg}")
        if not ok:
            continue
        state["recapped"][w["ca"]] = {
            "ts": time.time(),
            "sym": w["sym"],
            "gain_pct": round(w["gain_pct"], 1),
            "call_mc": round(w["call_mc"]),
            "peak_mc": round(w["peak_mc"]),
        }
        posted += 1
        save_state(state)
    log(f"posted {posted}")
    return 0


def main():
    try:
        return run()
    except Exception as e:  # never leak a token through a traceback
        tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        log("unexpected error:", redact(f"{type(e).__name__}: {e}", tok))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

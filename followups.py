"""2x/3x alerts, dump warnings, locked teasers, and 2x reveals.

Market caps come from DexScreener, plus a GeckoTerminal high when that price
scale matches. No number is filled in.
"""
import os
import time
from datetime import datetime, timezone

import requests

import links
import templates

DUMP_WINDOW = 72 * 3600
TEASER_CAP = 6
OHLCV_MAX = 8
OHLCV_MAX_MULTIPLE = 1000.0
SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
GECKO = {"Accept": "application/json;version=20230302", "User-Agent": UA["User-Agent"]}

TEASER_TEXT = "🔒 VIP just got a new call. Members are in early. Join VIP 👑 to see it"

SESSION = requests.Session()
SESSION.headers.update(UA)


def log(*a):
    print("[followup]", *a, flush=True)


def redact(s, token):
    return s.replace(token, "***") if token else s


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


MILESTONE_MULT = (("2x", 2), ("3x", 3), ("5x", 5), ("10x", 10))


def new_milestones(call_mc, reached_mc, already):
    if call_mc is None or call_mc <= 0 or reached_mc is None or reached_mc <= 0:
        return []
    sent = set(already or [])
    return [kind for kind, mult in MILESTONE_MULT if reached_mc >= mult * call_mc and kind not in sent]


def dump_due(call_mc, peak_mc, current_mc, age_s, already):
    if already:
        return False
    if age_s is None or age_s < 0 or age_s > DUMP_WINDOW:
        return False
    if call_mc is None or call_mc <= 0 or peak_mc is None or current_mc is None or current_mc <= 0:
        return False
    if peak_mc <= call_mc:
        return False
    return current_mc <= peak_mc * 0.5


def teaser_allowed(state, now):
    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    info = state.get("free_teasers") or {}
    if info.get("utc_day") != day:
        return True
    try:
        count = int(info.get("count") or 0)
    except (TypeError, ValueError):
        count = 0
    return count < TEASER_CAP


def mark_teaser(state, now):
    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    info = state.get("free_teasers") or {}
    if info.get("utc_day") == day:
        try:
            count = int(info.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
    else:
        count = 0
    state["free_teasers"] = {"utc_day": day, "count": count + 1}


def _span(call_ts, now):
    """Short honest age, without the word 'ago'."""
    if not isinstance(call_ts, (int, float)) or now < call_ts:
        return "just now"
    mins = int((now - call_ts) // 60)
    if mins < 1:
        return "just now"
    if mins < 120:
        return f"{mins} minutes"
    return f"{mins / 60:.1f} hours"


def milestone_text(sym, kind, call_mc, reached_mc, call_ts, now):
    pct = (reached_mc / call_mc - 1) * 100
    span = _span(call_ts, now)
    ago = span if span == "just now" else span + " ago"
    body = templates.MILESTONE_VIP.format(
        sym=sym, kind=kind, pct=pct, ago=ago,
        call_mc=links.fmt_money(call_mc), now_mc=links.fmt_money(reached_mc),
    )
    return "——— 🚀 MEME COIN LOUNGE RADAR ———\n" + body


def dump_text(sym):
    return f"⚠️ ${sym} down 50% from its high, take profit or get out"


def reveal_text(sym, kind, call_mc, reached_mc, call_ts, now):
    pct = (reached_mc / call_mc - 1) * 100
    ago = _span(call_ts, now)
    return templates.MILESTONE_FREE.format(
        kind=kind, sym=sym, pct=pct, ago=ago,
        call_mc=links.fmt_money(call_mc), now_mc=links.fmt_money(reached_mc),
    )


def mc_bucket(mc):
    if mc is None or mc <= 0:
        return "not measured"
    if mc < 50_000:
        return "under $50K"
    if mc < 150_000:
        return "$50–150K"
    if mc < 500_000:
        return "$150–500K"
    if mc < 1_500_000:
        return "$500K–$1.5M"
    return "over $1.5M"


def teaser_body(hint=None):
    hint = hint or {}
    chain = str(hint.get("chain") or "Solana")
    labels = {"solana": "Solana", "bsc": "BSC", "base": "BASE", "ink": "INK", "robinhood": "Robinhood"}
    chain = labels.get(chain.lower(), chain)
    ago = "just now"
    called = hint.get("called_ts")
    if isinstance(called, (int, float)):
        ago = _span(called, time.time())
        if ago != "just now":
            ago = ago + " ago"
    score = hint.get("score")
    score_bit = f" (RugCheck {score:g})" if isinstance(score, (int, float)) else ""
    return templates.TEASER.format(
        chain=chain, ago=ago, score=score_bit, bucket=mc_bucket(hint.get("mc")), cta=links.join_cta(),
    )


def reveal_keyboard(chart_url):
    row = []
    if chart_url:
        row.append({"text": "📊 Chart", "url": chart_url})
    row.append({"text": "Join VIP 👑", "url": links.VIP_JOIN_URL})
    return {"inline_keyboard": [row, [links.share_button()]]}


def join_keyboard():
    return {"inline_keyboard": [
        [{"text": "Join VIP 👑", "url": links.VIP_JOIN_URL}],
        [links.share_button()],
    ]}


def _revealed(rec, kind):
    rev = rec.get("free_reveals")
    if isinstance(rev, dict) and kind in rev:
        return True
    if kind == "2x" and rec.get("free_revealed") and not isinstance(rev, dict):
        return True
    return False


def plan(rec, current_mc, reached_mc, now):
    """What to send for one call. Empty when the numbers do not qualify."""
    call_mc = num(rec.get("mc"))
    ts = rec.get("ts")
    sym = str(rec.get("sym") or "").strip().lstrip("$")
    if call_mc is None or call_mc <= 0 or not isinstance(ts, (int, float)) or not sym:
        return []
    if now - ts > DUMP_WINDOW or now < ts:
        return []
    if current_mc is None or current_mc <= 0 or reached_mc is None or reached_mc <= 0:
        return []
    chart = rec.get("pair_url")
    out = []
    already = rec.get("milestones") or {}
    fresh = new_milestones(call_mc, reached_mc, already)
    for kind in fresh:
        out.append({
            "channel": "vip",
            "kind": kind,
            "text": milestone_text(sym, kind, call_mc, reached_mc, ts, now),
            "markup": links.vip_keyboard(rec.get("ca") or "", chart, chain=rec.get("chain")),
        })
        if not _revealed(rec, kind):
            out.append({
                "channel": "free",
                "kind": "reveal",
                "milestone": kind,
                "text": reveal_text(sym, kind, call_mc, reached_mc, ts, now) + "\n" + links.join_cta(),
                "markup": reveal_keyboard(chart),
            })
    if os.environ.get("FOLLOW_LEVELS", "").strip() == "1":
        gain = (current_mc - call_mc) / call_mc
        if gain >= templates.TP_GAIN and not rec.get("tp_sent"):
            out.append({
                "channel": "vip", "kind": "tp",
                "text": templates.TP_TEXT.format(
                    sym=sym, pct=gain * 100, call_mc=links.fmt_money(call_mc), now_mc=links.fmt_money(current_mc),
                ),
                "markup": links.vip_keyboard(rec.get("ca") or "", chart, chain=rec.get("chain")),
            })
        if gain <= templates.STOP_LOSS and not rec.get("stop_sent"):
            out.append({
                "channel": "vip", "kind": "stop",
                "text": templates.STOP_TEXT.format(
                    sym=sym, pct=gain * 100, call_mc=links.fmt_money(call_mc), now_mc=links.fmt_money(current_mc),
                ),
                "markup": links.vip_keyboard(rec.get("ca") or "", chart, chain=rec.get("chain")),
            })
    if dump_due(call_mc, reached_mc, current_mc, now - ts, bool(rec.get("dump_sent"))):
        out.append({
            "channel": "vip",
            "kind": "dump",
            "text": dump_text(sym),
            "markup": links.vip_keyboard(rec.get("ca") or "", chart, chain=rec.get("chain")),
        })
    return out


def telegram_retry_after(response, default=3, cap=10):
    try:
        raw = (response.json().get("parameters") or {}).get("retry_after", default)
        return min(max(int(raw), 1), cap)
    except (TypeError, ValueError, AttributeError):
        return default


def post_message(token, chat_id, text, reply_markup=None):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    err = "no response"
    for attempt in range(3):
        try:
            r = SESSION.post(url, json=payload, timeout=15)
            if r.status_code == 429:
                err = "HTTP 429"
                if attempt == 2:
                    break
                time.sleep(telegram_retry_after(r))
                continue
            if r.status_code == 200 and r.json().get("ok"):
                return True, "sent"
            return False, f"Telegram HTTP {r.status_code}: {redact(r.text[:150], token)}"
        except requests.RequestException:
            err = "RequestException"
            if attempt == 2:
                break
            time.sleep(1.0 * (attempt + 1))
    return False, f"Telegram error: {err}"


def get_json(url, timeout=12, tries=2, params=None, headers=None):
    timeout = min(timeout, 15)
    err = None
    for i in range(tries):
        try:
            r = SESSION.get(url, timeout=timeout, params=params, headers=headers)
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                wait = min(1.5 * (2 ** i), 8)
                ra = r.headers.get("Retry-After")
                if ra and str(ra).isdigit():
                    wait = min(max(wait, int(ra)), 10)
                if i < tries - 1:
                    time.sleep(wait)
                    continue
                return None, err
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


def _best_pair(pairs, ca):
    best = None
    best_key = None
    for p in pairs or []:
        if not isinstance(p, dict):
            continue
        addr = (p.get("baseToken") or {}).get("address")
        if str(addr or "").lower() != str(ca or "").lower():
            continue
        liq = num((p.get("liquidity") or {}).get("usd")) or 0
        quote = (p.get("quoteToken") or {}).get("address")
        key = (quote in (SOL_MINT, USDC_MINT), liq)
        if best is None or key > best_key:
            best, best_key = p, key
    return best


def _chain_for_ca(ca, rec=None):
    chain = str((rec or {}).get("chain") or "").lower()
    if chain in ("solana", "bsc", "base", "ink"):
        return chain
    if isinstance(ca, str) and ca.startswith("0x"):
        return "bsc"
    return "solana"


def fetch_quotes(cas, deadline=None, chains=None):
    found = {}
    chains = chains or {}
    grouped = {}
    for ca in cas:
        grouped.setdefault(_chain_for_ca(ca, {"chain": chains.get(ca)}), []).append(ca)
    for chain, group in grouped.items():
        for i in range(0, len(group), 30):
            if deadline is not None and time.time() > deadline:
                log("followup time budget reached during DexScreener quotes")
                return found
            chunk = group[i:i + 30]
            data, err = get_json("https://api.dexscreener.com/tokens/v1/" + chain + "/" + ",".join(chunk))
            if not isinstance(data, list):
                log("dexscreener batch failed:", err)
                continue
            for ca in chunk:
                p = _best_pair(data, ca)
                if not p:
                    continue
                mc = num(p.get("marketCap"))
                if mc is None:
                    mc = num(p.get("fdv"))
                if mc is None or mc <= 0:
                    continue
                found[ca] = {"current_mc": mc, "price": num(p.get("priceUsd")), "pair": p.get("pairAddress"), "url": p.get("url"), "chain": chain}
            time.sleep(0.25)
    return found


def fetch_ohlcv_peak(pair, call_ts, current_mc, current_price, chain="solana"):
    if not pair or not current_price or current_price <= 0 or not current_mc:
        return None
    network = chain if chain in ("solana", "bsc", "base", "ink") else "solana"
    url = f"https://api.geckoterminal.com/api/v2/networks/{network}/pools/{pair}/ohlcv/hour"
    data, err = get_json(url, params={"aggregate": 1, "limit": 72, "currency": "usd"}, headers=GECKO)
    if not isinstance(data, dict):
        log("ohlcv unavailable:", err)
        return None
    candles = ((data.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    highs = []
    for c in candles:
        if not isinstance(c, (list, tuple)) or len(c) < 3:
            continue
        ts, high = num(c[0]), num(c[2])
        if ts is None or high is None or high <= 0 or ts + 3600 < call_ts:
            continue
        highs.append(high)
    if not highs:
        return None
    high = max(highs)
    if high / current_price > OHLCV_MAX_MULTIPLE:
        log("ohlcv ignored (price scale does not match DexScreener)")
        return None
    return current_mc * (high / current_price)


def _sync(state, ca, **fields):
    for bucket in ("alerted", "call_log"):
        rec = (state.get(bucket) or {}).get(ca)
        if isinstance(rec, dict):
            rec.update(fields)


def maybe_teaser(state, token, dry_run, now=None, hint=None):
    now = time.time() if now is None else now
    if not teaser_allowed(state, now):
        log("free teaser skipped (6/day cap)")
        return
    text = teaser_body(hint)
    if dry_run or not token:
        print("\n----- would teaser FREE -----\n" + text + "\n----------------------------\n")
        return
    ok, msg = post_message(token, links.FREE_CHAT_ID, text, join_keyboard())
    log("free teaser:", msg)
    if ok:
        mark_teaser(state, now)


def run(state, token, dry_run, vip_chat, now=None, deadline=None):
    now = time.time() if now is None else now
    deadline = deadline if deadline is not None else now + 40
    rows = []
    for ca, rec in (state.get("alerted") or {}).items():
        if isinstance(rec, dict) and isinstance(rec.get("ts"), (int, float)):
            rows.append((ca, rec))
    rows.sort(key=lambda item: -item[1]["ts"])
    fresh = [(ca, rec) for ca, rec in rows if 0 <= now - rec["ts"] <= DUMP_WINDOW]
    if not fresh:
        return
    quotes = fetch_quotes(
        [ca for ca, _ in fresh],
        deadline,
        chains={ca: rec.get("chain") for ca, rec in fresh},
    )
    ohlcv_used = 0
    for ca, rec in fresh:
        if time.time() > deadline:
            log("followup time budget reached")
            break
        quote = quotes.get(ca)
        if not quote:
            log(f"skip {rec.get('sym')}: no DexScreener market cap")
            continue
        current = quote["current_mc"]
        reached = current
        stored = num(rec.get("peak_mc"))
        if stored is not None and stored > reached:
            reached = stored
        if ohlcv_used < OHLCV_MAX and time.time() < deadline:
            ohlcv_used += 1
            extra = fetch_ohlcv_peak(
                quote.get("pair"), rec["ts"], current, quote.get("price"),
                chain=rec.get("chain") or quote.get("chain") or "solana",
            )
            time.sleep(0.3)
            if extra is not None and extra > reached:
                reached = extra
        chart = quote.get("url") or rec.get("pair_url")
        if not dry_run:
            fields = {"last_mc": round(current), "peak_mc": round(reached)}
            if chart:
                fields["pair_url"] = chart
            _sync(state, ca, **fields)
            rec.update(fields)
        planned = plan({**rec, "ca": ca, "pair_url": chart or rec.get("pair_url")}, current, reached, now)
        for item in planned:
            chat = vip_chat if item["channel"] == "vip" else links.FREE_CHAT_ID
            if dry_run or not token:
                print(f"\n----- would post {item['channel']} {item['kind']} -----\n" + item["text"] + "\n")
                continue
            ok, msg = post_message(token, chat, item["text"], item["markup"])
            log(f"{item['kind']} {rec.get('sym')}: {msg}")
            if not ok:
                continue
            if item["kind"] in ("2x", "3x", "5x", "10x"):
                ms = dict(rec.get("milestones") or {})
                ms[item["kind"]] = now
                _sync(state, ca, milestones=ms)
                rec["milestones"] = ms
            elif item["kind"] == "reveal":
                reveals = dict(rec.get("free_reveals") or {})
                if isinstance(rec.get("free_revealed"), (int, float)) and "2x" not in reveals:
                    reveals["2x"] = rec["free_revealed"]
                reveals[item.get("milestone") or "2x"] = now
                _sync(state, ca, free_reveals=reveals, free_revealed=now)
                rec["free_reveals"] = reveals
                rec["free_revealed"] = now
            elif item["kind"] == "tp":
                _sync(state, ca, tp_sent=now)
                rec["tp_sent"] = now
            elif item["kind"] == "stop":
                _sync(state, ca, stop_sent=now)
                rec["stop_sent"] = now
            elif item["kind"] == "dump":
                _sync(state, ca, dump_sent=now)
                rec["dump_sent"] = now

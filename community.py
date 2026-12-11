"""Paid group gets every alert now. Free group gets a delayed subset, plus optional extras.

Already in the repo, and left alone: locked teasers, daily win clips, the weekly
scoreboard, and the morning pulse. This file adds only the delayed full alerts,
an honest daily recap of winners and losers, and an optional poll.
"""
import os
import time
from datetime import datetime, timezone

import links

def _on(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "on", "yes")


def _int_env(name, default, low, high):
    raw = os.environ.get(name, "").strip()
    try:
        n = int(raw) if raw else default
    except ValueError:
        n = default
    return max(low, min(n, high))


def free_every():
    """1 in N paid alerts is shared. 0 turns the share off."""
    return _int_env("FREE_ALERT_EVERY", 3, 0, 100)


def free_delay_minutes():
    return _int_env("FREE_ALERT_DELAY_MINUTES", 15, 1, 24 * 60)


def consider_free_share(state, text, meta, now=None):
    """Queue every Nth paid alert for the free group. The coin is not sent yet."""
    every = free_every()
    if every <= 0 or not links.free_chat_id():
        return False
    now = time.time() if now is None else now
    n = int(state.get("free_share_i") or 0) + 1
    state["free_share_i"] = n
    if n % every != 0:
        return False
    delay = free_delay_minutes()
    state.setdefault("free_queue", []).append({
        "due": now + delay * 60,
        "paid_ts": now,
        "delay_min": delay,
        "text": text,
        "ca": meta.get("ca") or "",
        "name": meta.get("name") or "",
        "sym": meta.get("sym") or "",
        "photo": meta.get("photo") or "",
        "chart": meta.get("chart") or "",
        "tweet": meta.get("tweet") or "",
    })
    return True


def pop_due_free(state, now=None):
    """Take alerts whose delay has elapsed. Leave the rest queued."""
    now = time.time() if now is None else now
    due, wait = [], []
    for item in state.get("free_queue") or []:
        if isinstance(item, dict) and isinstance(item.get("due"), (int, float)) and item["due"] <= now:
            due.append(item)
        elif isinstance(item, dict):
            wait.append(item)
    state["free_queue"] = wait
    return due


def requeue_free(state, item):
    state.setdefault("free_queue", []).append(item)


def free_caption(item, now=None):
    now = time.time() if now is None else now
    paid = item.get("paid_ts")
    mins = item.get("delay_min") or 15
    if isinstance(paid, (int, float)) and now >= paid:
        mins = max(1, int((now - paid) // 60))
    extra = f"Paid members got this {mins} min ago."
    text = (item.get("text") or "").rstrip()
    if "Not financial advice, DYOR." in text:
        text = text.replace("Not financial advice, DYOR.", extra + "\nNot financial advice, DYOR.")
    else:
        text = text + "\n" + extra
    return text


def free_keyboard(item):
    kb = links.vip_keyboard(item.get("ca") or "", item.get("chart") or None, item.get("tweet") or None)
    kb["inline_keyboard"].append([{"text": "Join Paid", "url": links.paid_join_url()}])
    return kb


def recap_enabled():
    return _on("DAILY_RECAP")


def recap_hour():
    return _int_env("DAILY_RECAP_HOUR", 23, 0, 23)


def recap_due(state, now=None):
    if not recap_enabled():
        return False
    now = time.time() if now is None else now
    dt = datetime.fromtimestamp(now, timezone.utc)
    if dt.hour < recap_hour():
        return False
    return state.get("daily_recap_day") != dt.strftime("%Y-%m-%d")


def mark_recap(state, now=None):
    now = time.time() if now is None else now
    state["daily_recap_day"] = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def calls_since(state, start, end):
    """Paid calls in [start, end) that have a symbol and a call market cap."""
    logged = state.get("call_log") if isinstance(state.get("call_log"), dict) else {}
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    rows = []
    for ca in set(logged) | set(alerted):
        rec = dict(logged.get(ca) or {})
        alt = alerted.get(ca) or {}
        if not rec:
            rec = dict(alt)
        ts = rec.get("ts")
        try:
            mc = float(rec.get("mc"))
        except (TypeError, ValueError):
            continue
        if not isinstance(ts, (int, float)) or mc <= 0 or not (start <= ts < end):
            continue
        sym = str(rec.get("sym") or alt.get("sym") or "").replace("<", "").replace(">", "").strip().lstrip("$")
        if not sym:
            continue
        chain = "robinhood" if str(ca).lower().startswith("0x") else "solana"
        rows.append({"ca": ca, "sym": sym, "mc": mc, "chain": chain, "ts": ts})
    return rows


def recap_text(rows):
    """Honest day list. Missing prices stay 'not measured'. None when there were no calls."""
    if not rows:
        return None
    lines = ["📋 <b>Today's calls, winners and losers</b>", "Change is from the call market cap to the latest one we could read.", ""]
    winners = losers = unmeasured = 0
    for r in rows:
        if r.get("pct") is None:
            unmeasured += 1
        elif r["pct"] >= 0:
            winners += 1
        else:
            losers += 1
    shown = sorted(rows, key=lambda r: -(r["pct"] if r.get("pct") is not None else -10**9))
    for r in shown[:20]:
        if r.get("pct") is None:
            lines.append(f"${r['sym']}  ·  called {links.fmt_money(r['mc'])}  ·  not measured")
            continue
        cur = r.get("current_mc")
        cur_s = links.fmt_money(cur) if isinstance(cur, (int, float)) and cur > 0 else "?"
        lines.append(f"${r['sym']}  ·  {r['pct']:+.0f}%  ·  {links.fmt_money(r['mc'])} → {cur_s}")
    extra = len(rows) - 20
    if extra > 0:
        lines.append(f"… and {extra} more")
    lines += ["", f"Up: {winners}. Down: {losers}. Not measured: {unmeasured}.", "Not financial advice, DYOR."]
    return "\n".join(lines)


def poll_enabled():
    return _on("POLL")


def poll_gap_seconds():
    return _int_env("POLL_HOURS", 24, 1, 24 * 14) * 3600


def poll_due(state, now=None):
    if not poll_enabled():
        return False
    now = time.time() if now is None else now
    last = state.get("poll_ts") or 0
    return not isinstance(last, (int, float)) or now - last >= poll_gap_seconds()


def mark_poll(state, now=None):
    state["poll_ts"] = time.time() if now is None else now


POLL_QUESTION = "Before the last call, did you read the contract?"
POLL_OPTIONS = ["Yes, I checked it", "Not yet", "I don't trade these"]

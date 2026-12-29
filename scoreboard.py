#!/usr/bin/env python3
"""Weekly and monthly scoreboard. Stats come only from state.json."""
import json
import os
import time
from datetime import datetime, timezone

import requests

import links
import templates

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get("STATE_PATH") or os.path.join(HERE, "state.json")
SESSION = requests.Session()
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def redact(s, token):
    return s.replace(token, "***") if token else s


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def load_state():
    try:
        with open(STATE_PATH) as f:
            s = json.load(f)
        if not isinstance(s, dict):
            return {}
        return s
    except (OSError, ValueError):
        return {}


def save_state(s):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1, sort_keys=True)
    os.replace(tmp, STATE_PATH)


def due_periods(now, forced=""):
    forced = (forced or "").strip().lower()
    if forced in ("weekly", "monthly"):
        return [forced]
    dt = datetime.fromtimestamp(now, timezone.utc)
    out = []
    if dt.weekday() == 6:
        out.append("weekly")
    if dt.day == 1:
        out.append("monthly")
    return out


def bounds(kind, now):
    if kind == "weekly":
        return now - 7 * 86400, now
    dt = datetime.fromtimestamp(now, timezone.utc)
    first = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if dt.day == 1:
        if first.month == 1:
            start = first.replace(year=first.year - 1, month=12)
        else:
            start = first.replace(month=first.month - 1)
        return start.timestamp(), first.timestamp()
    return first.timestamp(), now


def period_key(kind, end):
    dt = datetime.fromtimestamp(end - 1, timezone.utc)
    if kind == "monthly":
        return f"monthly:{dt.strftime('%Y-%m')}"
    return f"weekly:{datetime.fromtimestamp(end, timezone.utc).strftime('%Y-%m-%d')}"


def calls_between(state, start, end):
    logged = state.get("call_log") if isinstance(state.get("call_log"), dict) else {}
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    rows = []
    for ca in set(logged) | set(alerted):
        rec = dict(logged.get(ca) or {})
        alt = alerted.get(ca) or {}
        if not rec:
            rec = dict(alt)
        else:
            for key in ("peak_mc", "last_mc", "sym", "name"):
                if alt.get(key) not in (None, ""):
                    rec[key] = alt[key]
        ts = rec.get("ts")
        mc = num(rec.get("mc"))
        if not isinstance(ts, (int, float)) or mc is None or not (start <= ts < end):
            continue
        sym = str(rec.get("sym") or "").strip().lstrip("$")
        if not sym:
            continue
        peak = num(rec.get("peak_mc"))
        last = num(rec.get("last_mc"))
        best = peak if peak is not None else last
        rows.append({"ca": ca, "sym": sym, "mc": mc, "peak_mc": peak, "last_mc": last, "best_mc": best, "ts": ts})
    return rows


def summarize(rows):
    measured = [r for r in rows if r["best_mc"] is not None]
    for r in measured:
        r["mult"] = r["best_mc"] / r["mc"]
    hits = [r for r in measured if r["mult"] >= 2]
    wins = sorted((r for r in measured if r["best_mc"] > r["mc"]), key=lambda r: -r["mult"])
    best = max(measured, key=lambda r: r["mult"]) if measured else None
    worst_pool = []
    for r in measured:
        basis = r["last_mc"] if r["last_mc"] is not None else r["best_mc"]
        worst_pool.append({**r, "worst_mc": basis, "worst_mult": basis / r["mc"]})
    worst = min(worst_pool, key=lambda r: r["worst_mult"]) if worst_pool else None
    return {"n": len(rows), "measured": len(measured), "hits": len(hits), "best": best, "worst": worst, "wins": wins[:3]}


def _span(start, end):
    a = datetime.fromtimestamp(start, timezone.utc).strftime("%b %d")
    b = datetime.fromtimestamp(max(start, end - 1), timezone.utc).strftime("%b %d")
    return f"{a} – {b} UTC"


def _line(sym, mc, other, mult):
    return f"${sym} {(mult - 1) * 100:+.0f}% ({links.fmt_money(mc)} → {links.fmt_money(other)})"


def vip_text(summary, kind, start, end, all_rows=None, state=None):
    if summary["n"] == 0:
        return None
    title = "Weekly scoreboard" if kind == "weekly" else "Monthly scoreboard"
    lines = [f"📊 {title}", _span(start, end), "", f"Calls: {summary['n']}"]
    if summary["measured"] == 0:
        lines.append("Hit 2x: not measured yet")
    else:
        pct = round(100 * summary["hits"] / summary["measured"])
        lines.append(f"Hit 2x: {summary['hits']} of {summary['measured']} measured ({pct}%)")
        missing = summary["n"] - summary["measured"]
        if missing:
            lines.append(f"{missing} not measured yet")
    if summary["best"]:
        b = summary["best"]
        lines.append("Best: " + _line(b["sym"], b["mc"], b["best_mc"], b["mult"]))
    else:
        lines.append("Best: not measured yet")
    if summary["worst"]:
        w = summary["worst"]
        lines.append("Worst: " + _line(w["sym"], w["mc"], w["worst_mc"], w["worst_mult"]))
    else:
        lines.append("Worst: not measured yet")
    lines += all_time_lines(all_rows or [])
    try:
        import source_scorecard
        lines += source_scorecard.scoreboard_lines(state)
    except Exception:
        pass
    lines += ["", "Not financial advice.", links.trade_line()]
    return "\n".join(lines)


def all_time_lines(rows):
    """Honest lifetime stats. Unmeasured calls are counted, not given a made-up percent."""
    if not rows:
        return []
    measured = [r for r in rows if r.get("best_mc")]
    hits = [r for r in measured if r["best_mc"] >= 2 * r["mc"]]
    lines = ["", templates.ALL_TIME_TITLE, f"Calls: {len(rows)}"]
    if not measured:
        lines.append("Win rate: not measured yet")
        return lines
    pct = round(100 * len(hits) / len(measured))
    lines.append(f"Hit 2x: {len(hits)} of {len(measured)} measured ({pct}%)")
    missing = len(rows) - len(measured)
    if missing:
        lines.append(f"{missing} not measured yet")
    best = sorted(measured, key=lambda r: -r["best_mc"] / r["mc"])[:3]
    for r in best:
        mult = r["best_mc"] / r["mc"]
        lines.append("Best: " + _line(r["sym"], r["mc"], r["best_mc"], mult))
    return lines


def free_text(summary, kind, start, end, all_rows=None):
    lines = []
    if summary["n"] and summary["wins"]:
        title = "Weekly wins" if kind == "weekly" else "Monthly wins"
        lines = [f"📊 {title}", _span(start, end), ""]
        for w in summary["wins"]:
            lines.append(_line(w["sym"], w["mc"], w["best_mc"], w["mult"]))
    extra = all_time_lines(all_rows or [])
    if not lines and not extra:
        return None
    if not lines:
        lines = ["📊 Track record"]
    lines += extra
    lines += ["", "Join VIP 👑 for the calls early", links.join_cta(), links.trade_line(), ""]
    lines.append("📤 " + links.share_url())
    return "\n".join(lines)


def post_message(token, chat_id, text):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    err = "no response"
    for _ in range(3):
        try:
            r = SESSION.post(url, json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True}, timeout=20)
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
    now = time.time()
    periods = due_periods(now, os.environ.get("SCOREBOARD_PERIOD", ""))
    if not periods:
        log("no scoreboard period due")
        return 0
    state = load_state()
    sent = state.setdefault("scoreboard_sent", {})
    vip_chat = links.vip_chat_id()
    if not vip_chat:
        log("TELEGRAM_CHAT_ID is not set (repository variable or secret).")
        return 1
    changed = False
    failed = False
    for kind in periods:
        start, end = bounds(kind, now)
        rows = calls_between(state, start, end)
        summary = summarize(rows)
        lifetime = calls_between(state, 0, now + 1)
        key = period_key(kind, end)
        vip = vip_text(summary, kind, start, end, lifetime, state=state)
        free = free_text(summary, kind, start, end, lifetime)
        if vip is None and free is None:
            log(f"{kind}: no calls, nothing posted")
            continue
        if vip and not sent.get(key + ":vip"):
            ok, msg = post_message(token, vip_chat, vip)
            log(f"{kind} vip:", msg)
            if ok:
                sent[key + ":vip"] = now
                changed = True
            else:
                failed = True
        if free and not sent.get(key + ":free"):
            ok, msg = post_message(token, links.FREE_CHAT_ID, free)
            log(f"{kind} free:", msg)
            if ok:
                sent[key + ":free"] = now
                changed = True
            else:
                failed = True
    if changed:
        save_state(state)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

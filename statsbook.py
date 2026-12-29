"""Alert performance by source, plus the PAPER phantom account.

Nothing here sends an order. Win rate and average return use market-cap
changes that were actually stored. A blank average stays null, not zero.
"""
import json
import os
import time

import settings

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.environ.get("STATS_PATH") or os.path.join(HERE, "logs", "stats.json")
SOURCES = ("tweet", "phantom", "early", "elon_trump")


def keywords():
    raw = settings.section("elon_trump").get("keywords") or []
    return [str(item).lower() for item in raw if str(item).strip()]


def mentions_elon_trump(metrics):
    blob = " ".join(str(metrics.get(key) or "") for key in ("name", "sym", "tweet_text", "tweet_handle")).lower()
    return any(word in blob for word in keywords())


def lane_of(metrics):
    lane = str((metrics or {}).get("lane") or "").lower()
    if lane in ("phantom", "early", "tweet"):
        return lane
    source = str((metrics or {}).get("source") or "")
    if source == "x" or (metrics or {}).get("tweet_url"):
        return "tweet"
    if source == "dexscreener":
        return "dex_fallback"
    if source == "fresh":
        return "fresh"
    if source in ("early", "phantom", "sol_early_trending", "terminal_wallets"):
        return source
    if lane in ("sol_early_trending", "terminal_wallets", "runner", "bundle_sold"):
        return lane
    if source == "bundle_sold" or (metrics or {}).get("bundle_sold"):
        return "bundle_sold"
    if source == "runner" or (metrics or {}).get("runner"):
        return "runner"
    return lane or "fresh"


def _book(state):
    book = state.setdefault("alert_stats", {})
    if not isinstance(book.get("open"), dict):
        book["open"] = {}
    if not isinstance(book.get("closed"), list):
        book["closed"] = []
    return book


def record_alert(state, metrics):
    """Remember a posted call so a later market cap can become a return."""
    if not isinstance(state, dict) or not isinstance(metrics, dict):
        return
    mc = metrics.get("mc")
    if isinstance(mc, bool) or not isinstance(mc, (int, float)) or mc <= 0:
        return
    book = _book(state)
    book["open"][metrics.get("ca") or ""] = {
        "ca": metrics.get("ca"),
        "sym": metrics.get("sym"),
        "source": lane_of(metrics),
        "elon_trump": mentions_elon_trump(metrics),
        "entry_mc": float(mc),
        "ts": time.time(),
        "status": "open",
    }


def _return_pct(entry, latest):
    if not isinstance(entry, (int, float)) or not isinstance(latest, (int, float)):
        return None
    if isinstance(entry, bool) or isinstance(latest, bool) or entry <= 0 or latest <= 0:
        return None
    return (latest / entry - 1.0) * 100.0


def refresh(state, now=None):
    """Close alert records once the round is over. Uses last_mc already on the call."""
    if not isinstance(state, dict):
        return {}
    now = time.time() if now is None else now
    hours = float(settings.section("paper").get("round_hours") or 24)
    limit = hours * 3600
    book = _book(state)
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    still_open = {}
    for ca, rec in list(book["open"].items()):
        if not isinstance(rec, dict):
            continue
        saved = alerted.get(ca) if isinstance(alerted.get(ca), dict) else {}
        latest = saved.get("last_mc")
        ret = _return_pct(rec.get("entry_mc"), latest)
        if ret is not None:
            rec["last_mc"] = latest
            rec["return_pct"] = round(ret, 2)
        age = now - rec.get("ts", now)
        if isinstance(rec.get("ts"), (int, float)) and age >= limit and ret is not None:
            rec["status"] = "closed"
            rec["closed_ts"] = now
            book["closed"].append(rec)
        else:
            still_open[ca] = rec
    book["open"] = still_open
    book["closed"] = book["closed"][-200:]
    payload = build_payload(state)
    write(payload)
    return payload


def _summary(rows):
    closed = [row for row in rows if row.get("status") == "closed" and isinstance(row.get("return_pct"), (int, float))]
    wins = [row["return_pct"] for row in closed if row["return_pct"] > 0]
    losses = [row["return_pct"] for row in closed if row["return_pct"] <= 0]
    return {
        "closed_trades": len(closed),
        "open": sum(1 for row in rows if row.get("status") != "closed"),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(closed)) if closed else None,
        "avg_return_pct": (sum(row["return_pct"] for row in closed) / len(closed)) if closed else None,
        "avg_gain_pct": (sum(wins) / len(wins)) if wins else None,
        "avg_loss_pct": (sum(losses) / len(losses)) if losses else None,
    }


def _paper_block(state):
    paper = state.get("paper") if isinstance(state.get("paper"), dict) else {}
    closed = [row for row in (paper.get("closed") or []) if isinstance(row, dict)]
    by_source = {}
    for name in ("carrier_pigeon", "quiet_librarian", "combined"):
        by_source[name] = _summary([row for row in closed if row.get("signal") == name])
    overall = _summary([{**row, "status": "closed"} for row in closed])
    return {
        "label": "PAPER",
        "live_execution": False,
        "size_usd": settings.section("paper").get("size_usd"),
        "stop_loss_pct": settings.section("paper").get("stop_loss_pct"),
        "round_hours": settings.section("paper").get("round_hours"),
        "open_position": paper.get("open"),
        "rejected": int(paper.get("rejected") or 0),
        "max_drawdown_pct": paper.get("max_drawdown_pct"),
        "wins": overall["wins"],
        "losses": overall["losses"],
        "win_rate": overall["win_rate"],
        "avg_gain_pct": overall["avg_gain_pct"],
        "avg_loss_pct": overall["avg_loss_pct"],
        "avg_return_pct": overall["avg_return_pct"],
        "closed_trades": overall["closed_trades"],
        "by_signal": by_source,
    }


def build_payload(state):
    book = _book(state) if isinstance(state, dict) else {"open": {}, "closed": []}
    rows = list(book["closed"]) + list(book["open"].values())
    performance = {}
    for source in ("tweet", "phantom", "early", "fresh", "dex_fallback", "sol_early_trending", "terminal_wallets"):
        performance[source] = _summary([row for row in rows if row.get("source") == source])
    performance["elon_trump"] = _summary([row for row in rows if row.get("elon_trump")])
    scorecard = {}
    if isinstance(state, dict) and isinstance(state.get("source_scorecard"), dict):
        scorecard = (state.get("source_scorecard") or {}).get("sources") or {}
    return {
        "label": "PAPER",
        "live_execution": False,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "note": "Returns are market-cap changes on posted calls, or the phantom paper account. No live orders.",
        "alert_performance": performance,
        "source_scorecard": scorecard,
        "paper_account": _paper_block(state if isinstance(state, dict) else {}),
    }


def stats_path():
    return os.environ.get("STATS_PATH") or PATH


def write(payload, path=None):
    target = path or stats_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w") as f:
        json.dump(payload, f, indent=1)
        f.write("\n")
    return target

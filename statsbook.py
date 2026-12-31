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
    if source == "x" or str(source).startswith("x_watch") or (metrics or {}).get("x_watch"):
        return source if str(source).startswith("x_watch") else "tweet"
    if (metrics or {}).get("tweet_url"):
        return "tweet"
    if source == "dexscreener":
        return "dex_fallback"
    if source == "fresh":
        return "fresh"
    if source in (
        "early", "phantom", "sol_early_trending", "terminal_wallets",
        "pump_graduating", "fresh_migration", "gecko_trending",
    ) or str(source).startswith("tg_"):
        return source
    if lane in ("sol_early_trending", "terminal_wallets", "runner", "bundle_sold", "big_runner"):
        return lane
    if source == "big_runner" or (metrics or {}).get("big_runner"):
        return "big_runner"
    if source == "bundle_sold" or (metrics or {}).get("bundle_sold"):
        return "bundle_sold"
    if source == "runner" or (metrics or {}).get("runner"):
        return "runner"
    return lane or "fresh"


def dedupe_closed(state):
    """Keep one closed row per call. Same CA and call time is one post, not four."""
    if not isinstance(state, dict):
        return 0
    book = _book(state)
    kept = []
    seen = {}
    removed = 0
    for row in book["closed"]:
        if not isinstance(row, dict):
            removed += 1
            continue
        key = (row.get("ca"), row.get("ts"))
        if key in seen:
            prev = kept[seen[key]]
            # Keep the later close, but the higher peak.
            peak = row.get("peak_mc")
            prev_peak = prev.get("peak_mc")
            if isinstance(peak, (int, float)) and (
                not isinstance(prev_peak, (int, float)) or peak > prev_peak
            ):
                prev["peak_mc"] = peak
            removed += 1
            continue
        seen[key] = len(kept)
        kept.append(row)
    book["closed"] = kept[-200:]
    return removed


def _closed_call(book, ca, ts):
    for row in book.get("closed") or []:
        if isinstance(row, dict) and row.get("ca") == ca and row.get("ts") == ts:
            return True
    return False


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
        "last_mc": float(mc),
        "peak_mc": float(mc),
        "min_mc_15m": float(mc),
        "ts": time.time(),
        "status": "open",
    }


def _return_pct(entry, latest):
    if not isinstance(entry, (int, float)) or not isinstance(latest, (int, float)):
        return None
    if isinstance(entry, bool) or isinstance(latest, bool) or entry <= 0 or latest <= 0:
        return None
    return (latest / entry - 1.0) * 100.0


DUMP_15M_PCT = 20.0
DUMP_15M_SAMPLE_MIN_SEC = 14 * 60
DUMP_15M_SAMPLE_MAX_SEC = 18 * 60
TRACK_OPEN_CAP = 60


def track_open_prices(state, price_fn, now=None):
    """Fill last_mc, running peak_mc, and the ~15m sample for every open call."""
    if not isinstance(state, dict) or price_fn is None:
        return 0
    now = time.time() if now is None else now
    book = _book(state)
    alerted = state.setdefault("alerted", {})
    if not isinstance(alerted, dict):
        state["alerted"] = alerted = {}
    pending = []
    for ca, rec in list(book["open"].items()):
        if isinstance(rec, dict) and ca:
            pending.append(ca)
        if len(pending) >= TRACK_OPEN_CAP:
            break
    # Also cover alerted calls the fast path posted before alert_stats saw them.
    for ca, rec in list(alerted.items()):
        if ca in book["open"] or not isinstance(rec, dict):
            continue
        if len(pending) >= TRACK_OPEN_CAP:
            break
        if _closed_call(book, ca, rec.get("ts")):
            continue
        pending.append(ca)
        mc = rec.get("mc")
        if isinstance(mc, (int, float)) and mc > 0:
            book["open"][ca] = {
                "ca": ca,
                "sym": rec.get("sym"),
                "source": rec.get("lane") or rec.get("source") or "fresh",
                "entry_mc": float(mc),
                "last_mc": rec.get("last_mc"),
                "peak_mc": rec.get("peak_mc"),
                "ts": rec.get("ts") or now,
                "status": "open",
            }
    prices = price_fn(pending) if pending else {}
    filled = 0
    for ca in pending:
        rec = book["open"].get(ca)
        if not isinstance(rec, dict):
            continue
        info = prices.get(ca) if isinstance(prices, dict) else None
        mc = info.get("mc") if isinstance(info, dict) else None
        if isinstance(mc, bool) or not isinstance(mc, (int, float)) or mc <= 0:
            # DexScreener sometimes omits market cap. Keep the call tracked.
            seed = rec.get("last_mc")
            if not isinstance(seed, (int, float)) or isinstance(seed, bool) or seed <= 0:
                seed = rec.get("entry_mc")
            if not isinstance(seed, (int, float)) or isinstance(seed, bool) or seed <= 0:
                saved = alerted.get(ca) if isinstance(alerted.get(ca), dict) else {}
                seed = saved.get("last_mc") or saved.get("mc")
            if not isinstance(seed, (int, float)) or isinstance(seed, bool) or seed <= 0:
                continue
            mc = float(seed)
        rec["last_mc"] = float(mc)
        peak = rec.get("peak_mc")
        if not isinstance(peak, (int, float)) or isinstance(peak, bool):
            peak = rec.get("entry_mc") or mc
        rec["peak_mc"] = max(float(peak), float(mc))
        age = now - rec.get("ts", now) if isinstance(rec.get("ts"), (int, float)) else 0
        if age <= 15 * 60:
            low = rec.get("min_mc_15m")
            if not isinstance(low, (int, float)) or isinstance(low, bool):
                low = mc
            rec["min_mc_15m"] = min(float(low), float(mc))
        if rec.get("mc_15m") is None and age >= DUMP_15M_SAMPLE_MIN_SEC and age <= 25 * 60:
            rec["mc_15m"] = float(mc)
        entry = rec.get("entry_mc")
        sample = rec.get("mc_15m")
        floor = rec.get("min_mc_15m")
        if isinstance(entry, (int, float)) and entry > 0:
            dropped = False
            if isinstance(floor, (int, float)) and floor <= entry * (1.0 - DUMP_15M_PCT / 100.0):
                dropped = True
            if isinstance(sample, (int, float)) and sample <= entry * (1.0 - DUMP_15M_PCT / 100.0):
                dropped = True
            if dropped:
                rec["dump_15m"] = True
            elif rec.get("mc_15m") is not None:
                rec["dump_15m"] = False
        saved = alerted.get(ca) if isinstance(alerted.get(ca), dict) else None
        if saved is not None:
            saved["last_mc"] = round(mc)
            saved_peak = saved.get("peak_mc")
            if not isinstance(saved_peak, (int, float)) or isinstance(saved_peak, bool):
                saved_peak = mc
            saved["peak_mc"] = round(max(float(saved_peak), float(mc)))
            if rec.get("mc_15m") is not None:
                saved["mc_15m"] = rec["mc_15m"]
            if rec.get("dump_15m") is not None:
                saved["dump_15m"] = rec["dump_15m"]
        filled += 1
    return filled


def refresh(state, now=None):
    """Close alert records once the round is over. Uses last_mc already on the call."""
    if not isinstance(state, dict):
        return {}
    now = time.time() if now is None else now
    hours = float(settings.section("paper").get("round_hours") or 24)
    limit = hours * 3600
    book = _book(state)
    dedupe_closed(state)
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    still_open = {}
    for ca, rec in list(book["open"].items()):
        if not isinstance(rec, dict):
            continue
        saved = alerted.get(ca) if isinstance(alerted.get(ca), dict) else {}
        latest = saved.get("last_mc")
        if latest is None:
            latest = rec.get("last_mc")
        peak = saved.get("peak_mc")
        if peak is None:
            peak = rec.get("peak_mc")
        if isinstance(peak, (int, float)) and not isinstance(peak, bool):
            rec["peak_mc"] = peak
        ret = _return_pct(rec.get("entry_mc"), latest)
        if ret is not None:
            rec["last_mc"] = latest
            rec["return_pct"] = round(ret, 2)
        age = now - rec.get("ts", now)
        if isinstance(rec.get("ts"), (int, float)) and age >= limit and ret is not None:
            rec["status"] = "closed"
            rec["closed_ts"] = now
            if not _closed_call(book, ca, rec.get("ts")):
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
    for source in ("tweet", "phantom", "early", "fresh", "dex_fallback", "sol_early_trending", "terminal_wallets", "big_runner"):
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

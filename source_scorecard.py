"""Per-source scorecard, mention tracking, and auto-distrust.

Free DexScreener lookups only. Safety checks are never loosened here.
A distrusted source is skipped as a posting source; coins still face the
same rug, holder, and liquidity blocks if another lane finds them.
"""
from __future__ import annotations

import time

# Auto-distrust. A source stays on until it has enough resolved coins.
DISTRUST_MIN_SAMPLES = 20
BUNDLE_SOLD_MIN_SAMPLES = 10
DISTRUST_WIN_RATE_MIN = 0.25
DISTRUST_RUG_RATE_MAX = 0.40
DISTRUST_CLAIM_ACCURACY_MIN = 0.50
WIN_PEAK_MULT = 1.50          # +50% peak or better within 24h
RUG_DRAWDOWN = 0.20           # current MC at or under 20% of the call/post MC
DUMP_15M_PCT = 20.0           # posted coin dropped more than 20% from post MC within 15m
TRACK_CAP = 80
REFRESH_CAP = 30
CLAIM_SLACK = 0.90            # claimed gain counts as real if peak reached 90% of it

SOURCES = (
    "sol_early_trending",
    "terminal_wallets",
    "runner",
    "big_runner",
    "bundle_sold",
    "tweet",
    "early",
    "phantom",
    "fresh",
    "dex_fallback",
    "pump_graduating",
    "fresh_migration",
    "gecko_trending",
    "tg_sol_early",
    "tg_spydefi",
    "tg_mad_apes_gambles",
    "tg_gubbinscalls",
    "tg_VitaliksGambles",
    "tg_SmugCalls",
    "tg_malpa_call",
    "x_watch",
)


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def ensure(state):
    book = state.setdefault("source_scorecard", {})
    if not isinstance(book, dict):
        state["source_scorecard"] = book = {}
    mentions = book.setdefault("mentions", [])
    if not isinstance(mentions, list):
        book["mentions"] = mentions = []
    sources = book.setdefault("sources", {})
    if not isinstance(sources, dict):
        book["sources"] = sources = {}
    distrusted = book.setdefault("distrusted", {})
    if not isinstance(distrusted, dict):
        book["distrusted"] = distrusted = {}
    return book


def is_distrusted(state, source):
    book = ensure(state)
    row = (book.get("distrusted") or {}).get(source)
    return bool(isinstance(row, dict) and row.get("on"))


def _mention_key(source, post_id, ca, ticker):
    return f"{source}:{post_id}:{ca or ''}:{str(ticker or '').upper()}"


def record_mention(state, row):
    """Log one channel mention, posted or not."""
    book = ensure(state)
    mentions = book["mentions"]
    key = _mention_key(row.get("source"), row.get("post_id"), row.get("ca"), row.get("ticker"))
    for existing in mentions:
        if isinstance(existing, dict) and existing.get("key") == key:
            return existing
    item = dict(row)
    item["key"] = key
    item.setdefault("peak_mc", item.get("mc_at_post"))
    item.setdefault("current_mc", item.get("mc_at_post"))
    mentions.append(item)
    if len(mentions) > TRACK_CAP:
        book["mentions"] = mentions[-TRACK_CAP:]
    return item


def _window_field(age_s, hours):
    return age_s >= hours * 3600


def update_mention_prices(state, price_fn, now=None):
    """Fill current/peak MC and the 1h/6h/24h marks. price_fn(cas) -> {ca: {mc, liq}}."""
    book = ensure(state)
    now = time.time() if now is None else now
    pending = []
    for row in book["mentions"]:
        if not isinstance(row, dict):
            continue
        ca = row.get("ca")
        if not ca:
            continue
        pending.append(row)
        if len(pending) >= REFRESH_CAP:
            break
    cas = []
    seen = set()
    for row in pending:
        ca = row["ca"]
        if ca not in seen:
            seen.add(ca)
            cas.append(ca)
    prices = price_fn(cas) if cas else {}
    for row in pending:
        info = prices.get(row["ca"]) if isinstance(prices, dict) else None
        if not isinstance(info, dict):
            continue
        mc = _num(info.get("mc"))
        liq = _num(info.get("liq"))
        if mc is None:
            continue
        row["current_mc"] = mc
        peak = _num(row.get("peak_mc")) or mc
        row["peak_mc"] = max(peak, mc)
        if liq is not None:
            row["current_liq"] = liq
            start_liq = _num(row.get("liq_at_post"))
            if start_liq and start_liq > 0 and liq < start_liq * 0.2:
                row["liq_pulled"] = True
        post_ts = _num(row.get("post_ts")) or now
        age = now - post_ts
        for hours, mc_key, peak_key in (
            (1, "mc_1h", "peak_1h"),
            (6, "mc_6h", "peak_6h"),
            (24, "mc_24h", "peak_24h"),
        ):
            if _window_field(age, hours) and row.get(mc_key) is None:
                row[mc_key] = mc
                row[peak_key] = row["peak_mc"]
        if age >= 24 * 3600:
            row["resolved"] = True
        _mark_claim(row)
    return len(pending)


def _mark_claim(row):
    claimed = _num(row.get("claimed_mult"))
    if claimed is None or claimed <= 1:
        return
    entry = _num(row.get("mc_at_post"))
    peak = _num(row.get("peak_mc"))
    if not entry or not peak or entry <= 0:
        return
    real = peak / entry
    row["real_mult"] = round(real, 3)
    row["claim_verified"] = real >= claimed * CLAIM_SLACK
    row["claim_status"] = "verified" if row["claim_verified"] else "exaggerated"


def _lane_rows(state, source):
    rows = []
    logged = state.get("call_log") if isinstance(state.get("call_log"), dict) else {}
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    for ca in set(logged) | set(alerted):
        rec = dict(logged.get(ca) or {})
        alt = alerted.get(ca) if isinstance(alerted.get(ca), dict) else {}
        if alt:
            rec.update({k: alt[k] for k in ("peak_mc", "last_mc", "lane", "source") if alt.get(k) not in (None, "")})
        lane = str(rec.get("lane") or rec.get("source") or "")
        if source == "tweet" and lane in ("tweet", "x"):
            rows.append(rec)
        elif lane == source:
            rows.append(rec)
    return rows


def _resolved_mention(row, now):
    if row.get("resolved"):
        return True
    post_ts = _num(row.get("post_ts"))
    return bool(post_ts and now - post_ts >= 24 * 3600 and _num(row.get("mc_at_post")))


def score_source(state, source, now=None):
    now = time.time() if now is None else now
    book = ensure(state)
    wins = rugs = resolved = 0
    peak_mults = []
    claims = verified = 0
    if source == "sol_early_trending" or str(source).startswith("tg_") or str(source).startswith("x_watch"):
        for row in book["mentions"]:
            if not isinstance(row, dict) or row.get("source") != source:
                continue
            if not row.get("ca") or not _resolved_mention(row, now):
                continue
            entry = _num(row.get("mc_at_post"))
            peak = _num(row.get("peak_24h") or row.get("peak_mc"))
            last = _num(row.get("mc_24h") or row.get("current_mc"))
            if not entry or entry <= 0 or peak is None:
                continue
            resolved += 1
            peak_mults.append(peak / entry)
            if peak >= entry * WIN_PEAK_MULT:
                wins += 1
            if (last is not None and last <= entry * RUG_DRAWDOWN) or row.get("liq_pulled"):
                rugs += 1
            if _num(row.get("claimed_mult")):
                claims += 1
                if row.get("claim_verified"):
                    verified += 1
    else:
        for rec in _lane_rows(state, source):
            entry = _num(rec.get("mc"))
            peak = _num(rec.get("peak_mc"))
            last = _num(rec.get("last_mc"))
            ts = _num(rec.get("ts"))
            if not entry or entry <= 0 or peak is None:
                continue
            if ts and now - ts < 24 * 3600 and last is None:
                continue
            resolved += 1
            peak_mults.append(peak / entry)
            if peak >= entry * WIN_PEAK_MULT:
                wins += 1
            if last is not None and last <= entry * RUG_DRAWDOWN:
                rugs += 1
    win_rate = (wins / resolved) if resolved else None
    rug_rate = (rugs / resolved) if resolved else None
    avg_peak = (sum(peak_mults) / len(peak_mults)) if peak_mults else None
    claim_accuracy = (verified / claims) if claims else None
    dump_n, dump_hits = _dump_15m_counts(state, source)
    dump_rate = (dump_hits / dump_n) if dump_n else None
    return {
        "source": source,
        "resolved": resolved,
        "wins": wins,
        "rugs": rugs,
        "win_rate": None if win_rate is None else round(win_rate, 4),
        "avg_peak_mult": None if avg_peak is None else round(avg_peak, 3),
        "rug_rate": None if rug_rate is None else round(rug_rate, 4),
        "claims": claims,
        "claim_accuracy": None if claim_accuracy is None else round(claim_accuracy, 4),
        "dump_15m_n": dump_n,
        "dump_15m_rate": None if dump_rate is None else round(dump_rate, 4),
    }


def _dump_15m_counts(state, source=None):
    """Posted coins with a 15m sample. source=None is overall."""
    rows = []
    book = (state or {}).get("alert_stats") if isinstance(state, dict) else None
    if isinstance(book, dict):
        rows.extend(list((book.get("open") or {}).values()))
        rows.extend(book.get("closed") or [])
    alerted = (state or {}).get("alerted") if isinstance(state, dict) else None
    if isinstance(alerted, dict):
        rows.extend(alerted.values())
    seen = set()
    n = hits = 0
    for rec in rows:
        if not isinstance(rec, dict):
            continue
        ca = rec.get("ca")
        if ca in seen:
            continue
        lane = str(rec.get("source") or rec.get("lane") or "")
        if source and lane != source and not (source == "tweet" and lane in ("tweet", "x")):
            continue
        if rec.get("dump_15m") is None and rec.get("mc_15m") is None:
            continue
        seen.add(ca)
        n += 1
        if rec.get("dump_15m") is True:
            hits += 1
        else:
            entry = _num(rec.get("entry_mc") or rec.get("mc"))
            sample = _num(rec.get("mc_15m") or rec.get("min_mc_15m"))
            if entry and sample is not None and sample <= entry * (1.0 - DUMP_15M_PCT / 100.0):
                hits += 1
    return n, hits


def distrust_reason(score):
    if not isinstance(score, dict):
        return ""
    need = BUNDLE_SOLD_MIN_SAMPLES if score.get("source") == "bundle_sold" else DISTRUST_MIN_SAMPLES
    if int(score.get("resolved") or 0) < need:
        return ""
    reasons = []
    win_rate = score.get("win_rate")
    rug_rate = score.get("rug_rate")
    claim_accuracy = score.get("claim_accuracy")
    if isinstance(win_rate, (int, float)) and win_rate < DISTRUST_WIN_RATE_MIN:
        reasons.append(f"win rate {win_rate:.0%} under {DISTRUST_WIN_RATE_MIN:.0%}")
    if isinstance(rug_rate, (int, float)) and rug_rate > DISTRUST_RUG_RATE_MAX:
        reasons.append(f"rug rate {rug_rate:.0%} over {DISTRUST_RUG_RATE_MAX:.0%}")
    if isinstance(claim_accuracy, (int, float)) and claim_accuracy < DISTRUST_CLAIM_ACCURACY_MIN:
        reasons.append(f"claim accuracy {claim_accuracy:.0%} under {DISTRUST_CLAIM_ACCURACY_MIN:.0%}")
    return "; ".join(reasons)


def refresh(state, price_fn=None, now=None, printer=None):
    """Update mention prices, rebuild the scorecard, and flip auto-distrust."""
    now = time.time() if now is None else now
    book = ensure(state)
    if price_fn is not None:
        update_mention_prices(state, price_fn, now=now)
    scores = {}
    for source in SOURCES:
        scores[source] = score_source(state, source, now=now)
        reason = distrust_reason(scores[source])
        prev = book["distrusted"].get(source) if isinstance(book["distrusted"].get(source), dict) else {}
        was_on = bool(prev.get("on"))
        if reason:
            book["distrusted"][source] = {"on": True, "why": reason, "ts": now}
            if not was_on and printer:
                printer(f"source {source} auto-distrusted: {reason}")
        elif was_on:
            book["distrusted"][source] = {"on": False, "why": "numbers recovered", "ts": now}
            if printer:
                printer(f"source {source} re-enabled: scorecard recovered")
        scores[source]["distrusted"] = bool(reason)
        scores[source]["distrust_why"] = reason
    overall_n, overall_hits = _dump_15m_counts(state, None)
    book["sources"] = scores
    book["overall"] = {
        "dump_15m_n": overall_n,
        "dump_15m_rate": None if not overall_n else round(overall_hits / overall_n, 4),
    }
    book["updated"] = now
    return scores


def scoreboard_lines(state):
    book = (state or {}).get("source_scorecard") if isinstance(state, dict) else None
    sources = (book or {}).get("sources") if isinstance(book, dict) else None
    if not isinstance(sources, dict) or not sources:
        return []
    lines = ["", "Source scorecard"]
    for source in SOURCES:
        row = sources.get(source) or {}
        if not row.get("resolved"):
            continue
        win = row.get("win_rate")
        rug = row.get("rug_rate")
        avg = row.get("avg_peak_mult")
        claim = row.get("claim_accuracy")
        bit = f"{source}: {row.get('resolved')} resolved"
        if isinstance(win, (int, float)):
            bit += f", win {win:.0%}"
        if isinstance(avg, (int, float)):
            bit += f", avg peak {avg:.2f}x"
        if isinstance(rug, (int, float)):
            bit += f", rug {rug:.0%}"
        if isinstance(claim, (int, float)):
            bit += f", claims {claim:.0%}"
        dump = row.get("dump_15m_rate")
        if isinstance(dump, (int, float)):
            bit += f", 15m dump {dump:.0%}"
        if row.get("distrusted"):
            bit += " (distrusted)"
        lines.append(bit)
    overall = (book or {}).get("overall") if isinstance(book, dict) else None
    if isinstance(overall, dict) and overall.get("dump_15m_n"):
        rate = overall.get("dump_15m_rate")
        if isinstance(rate, (int, float)):
            lines.append(f"overall: 15m dump {rate:.0%} of {overall.get('dump_15m_n')} sampled")
    return lines if len(lines) > 2 else []

"""One Telegram card for every lane.

Numbers are printed only when the caller measured them. Missing values are an
em dash. The caption stays within Telegram's 1024-character photo limit by
dropping the optional reason first. Every qualified coin uses the same six
sections. The origin line is "Unknown" unless a verified connection exists.
"""
import html
import os
import re

import templates

HEADER = "——— 🚀 MEME COIN LOUNGE RADAR ———"
NFA = templates.NFA
_STATUS_ID = re.compile(r"/status/(\d+)")


def esc(value):
    return html.escape(str(value), quote=False)


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def money(value):
    if not _num(value):
        return "—"
    if value < 1000:
        return f"${value:,.0f}"
    if value < 1_000_000:
        return f"${value / 1000:,.1f}K" if value < 100_000 else f"${value / 1000:,.0f}K"
    return f"${value / 1_000_000:,.2f}M"


def age_text(minutes):
    if not _num(minutes):
        return "—"
    if minutes < 120:
        return f"{minutes:.0f} min"
    if minutes < 2880:
        return f"{minutes / 60:.1f} hours"
    return f"{minutes / 1440:.1f} days"


def pct_text(value):
    if not _num(value):
        return "—"
    return f"{value:+.0f}%" if abs(value) >= 1 or value == 0 else f"{value:+.1f}%"


def holders_text(value):
    if not _num(value):
        return "—"
    return f"{int(value):,}"


def mark_pct(value, known, limit):
    """✅ inside 80% of the cap, ⚠️ up to the cap, ❌ over, — if unknown."""
    if known is False or not _num(value) or not _num(limit) or limit <= 0:
        return "—", "—"
    shown = f"{value:.1f}%"
    if value > limit:
        return "❌", shown
    if value >= limit * 0.8:
        return "⚠️", shown
    return "✅", shown


def mark_bundle(text):
    if not isinstance(text, str) or not text.strip():
        return "—", "—"
    low = text.lower()
    # The clear sentence names both patterns, so that check has to come first.
    if "no same-balance" in low or "no bundle" in low:
        return "✅", "clear"
    if "same-balance bundle" in low or "distributed bundle" in low or "bundle detected" in low:
        return "❌", esc(text)
    return "⚠️", esc(text)


def mark_lp(text):
    if not isinstance(text, str) or not text.strip():
        return "—", "—"
    low = text.lower()
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    locked = float(match.group(1)) if match else None
    if locked is not None and locked >= 90:
        return "✅", esc(text)
    if "not locked" in low or locked == 0:
        return "❌", esc(text)
    if "not reported" in low or locked is not None:
        return "⚠️", esc(text)
    return "⚠️", esc(text)


def mark_score(value, known):
    """RugCheck score_normalised: higher is riskier. 1 on a clean coin is ✅."""
    if known is False or not _num(value):
        return "—", "—"
    shown = f"{value:g}"
    if value > 50:
        return "❌", shown
    if value > 20:
        return "⚠️", shown
    return "✅", shown


def safety_rows(info, caps=None):
    info = info or {}
    caps = caps or {}
    dev_max = caps.get("dev", 5.0)
    ins_max = caps.get("insider", 10.0)
    top10_max = caps.get("top10", 25.0)
    top_max = caps.get("single", 5.0)
    rows = []
    for label, key, limit in (
        ("Dev", "creator_pct", dev_max),
        ("Insiders", "insiders", ins_max),
        ("Top wallet", "top_wallet", top_max),
        ("Top 10", "top10", top10_max),
    ):
        known = info.get(key + "_known", info.get(key) is not None)
        mark, shown = mark_pct(info.get(key), known, limit)
        rows.append(f"{mark} {label} {shown}")
    b_mark, b_shown = mark_bundle(info.get("bundle"))
    rows.append(f"{b_mark} Bundle {b_shown}")
    l_mark, l_shown = mark_lp(info.get("lp"))
    # The row already starts with "LP". Drop a second leading LP from the value.
    if isinstance(l_shown, str) and l_shown.lower().startswith("lp "):
        l_shown = l_shown[3:].lstrip()
    rows.append(f"{l_mark} LP {l_shown}")
    s_mark, s_shown = mark_score(info.get("score"), info.get("score_known", info.get("score") is not None))
    source = str(info.get("safety_source") or "")
    if source == "geckoterminal" or info.get("geckoterminal"):
        if info.get("score_known") and s_mark == "✅":
            rows.append("✅ GeckoTerminal pass")
        elif s_mark == "—":
            rows.append("— GeckoTerminal —")
        else:
            rows.append(f"{s_mark} GeckoTerminal {s_shown}")
        if info.get("holders_reported") is False:
            rows.append("Holder breakdown not reported")
    elif source == "goplus" or info.get("goplus"):
        if info.get("score_known") and s_mark == "✅":
            rows.append("✅ GoPlus pass")
        elif s_mark == "—":
            rows.append("— GoPlus —")
        else:
            rows.append(f"{s_mark} GoPlus {s_shown}")
    else:
        rows.append(f"{s_mark} RugCheck {s_shown}")
    dev_sell = info.get("dev_sold")
    if dev_sell is True:
        rows.append("❌ Dev sells seen")
    elif dev_sell is False:
        rows.append("✅ Dev sells none in the trades we could read")
    else:
        rows.append("— Dev sells —")
    return rows


def fxtwitter(tweet_url, handle):
    if not isinstance(tweet_url, str):
        return ""
    match = _STATUS_ID.search(tweet_url)
    if not match:
        return ""
    status = match.group(1)
    who = handle if isinstance(handle, str) and handle and re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle) else "i"
    return f"https://fxtwitter.com/{who}/status/{status}"


def _metric(value):
    if not _num(value):
        return "—"
    return f"{int(value):,}"


def compact_safety(info, caps=None):
    """Fewer lines so the six sections still fit in 1024 characters."""
    rows = safety_rows(info, caps)
    if len(rows) <= 4:
        return rows
    return [
        " · ".join(rows[0:2]),
        " · ".join(rows[2:4]),
        " · ".join(rows[4:]),
    ]


UNTWEETED_BEST_LABEL = "🔥 Best Coin of the Hour (Not Tweeted)"
UNTWEETED_TWEET_LINE = "Not tweeted — best coin of the hour"


def has_verified_tweet(m):
    """True when the card should keep the normal tweet / catalyst display."""
    m = m or {}
    url = m.get("tweet_url") if isinstance(m.get("tweet_url"), str) else ""
    if url.startswith("https://"):
        return True
    if m.get("narrative_verified"):
        return True
    if m.get("catalyst_id") or str(m.get("lane") or "") == "elon_trump":
        return True
    return False


def is_untweeted_best(m):
    """Untweeted runner alerts must be labeled so the channel knows they were not tweeted."""
    return not has_verified_tweet(m)


def tweet_lines(m):
    url = m.get("tweet_url") if isinstance(m.get("tweet_url"), str) else ""
    handle = str(m.get("tweet_handle") or "").lstrip("@")
    who = "@" + handle if handle else "@—"
    snippet = " ".join(str(m.get("tweet_text") or "").split())
    if len(snippet) > 80:
        snippet = snippet[:79] + "…"
    preview = fxtwitter(url, handle) if url.startswith("https://") else ""
    lines = ["𝕏 <b>Tweet</b>"]
    if is_untweeted_best(m):
        lines.append(UNTWEETED_TWEET_LINE)
        return lines, preview
    if snippet:
        lines.append(esc(snippet))
    if url.startswith("https://"):
        lines.append(f"{esc(who)} · {_metric(m.get('tweet_views'))} views")
        lines.append(preview or url)
    else:
        lines.append("—")
    return lines, preview


def why_line(m, entry_reason=""):
    why = " ".join(str((m or {}).get("why_created") or "").split())
    if why:
        return why
    if (m or {}).get("narrative_verified") and entry_reason:
        return " ".join(str(entry_reason).split())
    return "Unknown"


def build_card(m, info, confidence=None, hold_line=None, lane_tag="", entry_reason="", caps=None):
    """Return (html_caption, fxtwitter_url or ''). Six compact sections."""
    m = m or {}
    name = esc(m.get("name") or "—")
    sym = esc(str(m.get("sym") or "—").lstrip("$"))
    chain_key = str(m.get("chain") or "solana").lower()
    chain_label = {"solana": "SOL", "bsc": "BSC", "base": "BASE", "ink": "INK"}.get(chain_key, chain_key.upper() or "SOL")
    lines = [HEADER]
    if is_untweeted_best(m):
        lines.append(UNTWEETED_BEST_LABEL)
    lines += [
        "🪙 <b>Coin Info</b>",
        f"<b>{name}</b> · <b>${sym}</b>",
        f"Chain: {esc(chain_label)}",
        f"Age: {age_text(m.get('age_min'))}",
    ]
    if is_untweeted_best(m):
        lines.append(UNTWEETED_BEST_LABEL)
    lines += [
        "",
        "📊 <b>Market Stats</b>",
        f"MC {money(m.get('mc'))} | Liq {money(m.get('liq'))}",
        f"Vol {money(m.get('vol1h'))} | {pct_text(m.get('h1'))} | Holders {holders_text((info or {}).get('holders'))}",
        "",
        "🛡️ <b>Safety Check</b>",
        *compact_safety(info, caps),
        "",
    ]
    tweet, preview = tweet_lines(m)
    lines += tweet
    why = why_line(m, entry_reason)
    lines += [
        "",
        "❓ <b>Why It Was Created</b>",
        esc(why),
        "",
        "📄 <b>Contract</b>",
        f"<code>{esc(m.get('ca') or '—')}</code>",
        "",
        hold_line or templates.HOLD,
    ]
    if _num(confidence):
        lines.append(f"Long term: {int(round(confidence))}% confident")
    else:
        lines.append("Long term: —")
    if lane_tag:
        lines += ["", esc(lane_tag)]
    reason = " ".join(str(entry_reason or "").split())
    if reason and reason != why:
        lines.append(esc(reason))
    lines += ["", NFA]
    text = "\n".join(lines)
    if len(text) > 1024 and reason and reason != why:
        lines = [line for line in lines if line != esc(reason)]
        text = "\n".join(lines)
    if len(text) > 1024:
        # Drop the optional tweet snippet before touching the six required sections.
        snippet = esc(" ".join(str(m.get("tweet_text") or "").split())[:80])
        if snippet:
            lines = [line for line in lines if line != snippet and line != snippet[:79] + "…"]
            text = "\n".join(lines)
    if len(text) > 1024:
        text = text[:1020] + "…"
    return text, preview


def render_sample():
    """Fake card so the layout can be checked without calling Telegram."""
    mint = "FakeMint1111111111111111111111111111111111"
    metrics = dict(
        ca=mint, name="Radar Frog", sym="RFRG", chain="solana",
        mc=83400, liq=41000, vol1h=12000, h1=18, age_min=42,
        tweet_text="Radar frog is live", why_created="Unknown",
        tweet_url="https://x.com/i/web/status/99", tweet_handle="devtrades",
        tweet_likes=120, tweet_reposts=14, tweet_views=5400,
    )
    info = dict(
        holders=860, creator_pct=1.2, creator_known=True, insiders=2.4, insiders_known=True,
        top_wallet=3.1, top_wallet_known=True, top10=16.0, top10_known=True,
        bundle="top 19 holders checked, no same-balance or distributed bundle",
        lp="100% locked/burned (pumpswap)", score=8, score_known=True, dev_sold=False,
    )
    full, preview = build_card(
        metrics, info, confidence=54, lane_tag="🧠 PHANTOM SIGNAL",
        entry_reason="Buys lead on m5, h1, and h6 and liquidity is $41K.",
    )
    thin, _preview = build_card(
        dict(ca=mint, name="No Data", sym="NONE", chain="solana"),
        {}, confidence=None, lane_tag="⚡ EARLY — small size, high risk",
    )
    return full, thin, preview


def write_preview(path):
    full, thin, preview = render_sample()
    body = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Meme Coin Lounge radar preview</title>
<style>
  body {{ font-family: -apple-system, Segoe UI, sans-serif; background: #101014; color: #f4efe4; margin: 24px; }}
  .card {{ max-width: 420px; background: #1c1c22; border-radius: 16px; padding: 16px 18px; white-space: pre-wrap; line-height: 1.35; }}
  h1 {{ font-size: 18px; }}
  p {{ color: #b7b1a4; max-width: 640px; }}
  code {{ font-family: ui-monospace, monospace; }}
</style>
</head>
<body>
<h1>Fake-data preview (not a live alert)</h1>
<p>Rendered by alertcard.build_card. Missing figures are —. This file does not call Telegram.
Tweet preview link: {html.escape(preview)}</p>
<div class="card">{full}</div>
<h2>Missing data</h2>
<div class="card">{thin}</div>
</body>
</html>
"""
    # The caption is HTML. Show it as Telegram would, so do not escape the card itself.
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        f.write(body)
    return path

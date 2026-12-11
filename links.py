"""Public links. The VIP join URL is fixed; nothing else is an invite."""
import os
from urllib.parse import quote

import templates

VIP_JOIN_URL = "https://t.me/+QFDj5yQOi14zOGI5"
JOIN_CTA = "Join VIP 👑 https://t.me/+QFDj5yQOi14zOGI5"
AXIOM_URL_DEFAULT = "https://axiom.trade/@d2op"
FOMO_URL_DEFAULT = "https://fomo.family/r/d2op"
# Public referral link. Override with PHANTOM_REFERRAL_URL. Not combined with a
# token page: Phantom's token deeplink does not document a referral parameter.
PHANTOM_REFERRAL_DEFAULT = "https://phantom.com/r/devtrades09"
PAGES_URL = "https://vonisthegoat.github.io/Meme-coin-scanner/"
FREE_CHAT_ID = "@MemeCoinLoungeFree"


def axiom_url():
    return os.environ.get("AXIOM_REF_LINK", "").strip() or AXIOM_URL_DEFAULT


def fomo_url():
    return os.environ.get("FOMO_REF_LINK", "").strip() or FOMO_URL_DEFAULT


def _referral_id_ok(rid):
    return bool(rid) and len(rid) <= 32 and all(c.isalnum() or c == "_" for c in rid)


def phantom_url(ca=""):
    """Buy button. Default is the owner's referral link, used as-is.

    PHANTOM_REFERRAL_URL replaces it. PHANTOM_REFERRAL_ID builds
    https://phantom.com/r/<id> when the URL is unset. A `{ca}` in an override
    is filled in; the default link has no token address because Phantom does
    not document a referral-plus-token format.
    """
    raw = os.environ.get("PHANTOM_REFERRAL_URL", "").strip()
    if not raw:
        rid = os.environ.get("PHANTOM_REFERRAL_ID", "").strip()
        raw = f"https://phantom.com/r/{rid}" if _referral_id_ok(rid) else PHANTOM_REFERRAL_DEFAULT
    if "{ca}" in raw and ca:
        raw = raw.replace("{ca}", ca)
    if not raw.startswith("https://") or any(c in raw for c in ' "<>'):
        return PHANTOM_REFERRAL_DEFAULT
    return raw


def join_cta():
    """The only VIP invite line we will send."""
    cta = os.environ.get("WINS_CTA", "").strip()
    if not cta:
        return JOIN_CTA
    if VIP_JOIN_URL not in cta:
        return JOIN_CTA
    rest = cta.replace(VIP_JOIN_URL, "")
    if "t.me/" in rest or "http://" in rest or "https://" in rest:
        return JOIN_CTA
    return cta


def trade_line():
    return (
        f"Trade the calls on Axiom: {axiom_url()} "
        f"or Fomo (10% off fees): {fomo_url()}"
    )


def vip_chat_id():
    """Paid VIP channel. No chat id is built into the code."""
    return os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def fmt_money(x):
    return f"${x / 1000:,.0f}K" if x < 1_000_000 else f"${x / 1e6:,.2f}M"


def vip_keyboard(ca, chart_url=None, tweet_url=None):
    """Buy and trade links each get a full row. Chart and RugCheck share one short row."""
    rows = [[{"text": "👻 Buy on Phantom", "url": phantom_url(ca)}]]
    ax, fo = axiom_url(), fomo_url()
    if ax:
        rows.append([{"text": "⚡ Trade on Axiom", "url": ax}])
    if fo:
        rows.append([{"text": "🚀 Trade on Fomo (10% off fees)", "url": fo}])
    tools = []
    if chart_url:
        tools.append({"text": "📊 Chart", "url": chart_url})
    tools.append({"text": "🛡️ RugCheck", "url": f"https://rugcheck.xyz/tokens/{ca}"})
    rows.append(tools)
    if isinstance(tweet_url, str) and tweet_url.startswith("https://"):
        rows.append([{"text": "↗ Source", "url": tweet_url}])
    rows.append([share_button()])
    return {"inline_keyboard": rows}


def share_url():
    """Telegram's share sheet, pointed at the free channel."""
    return (
        "https://t.me/share/url?url="
        + quote(templates.FREE_CHANNEL_URL, safe="")
        + "&text="
        + quote(templates.SHARE_TEXT, safe="")
    )


def share_button():
    return {"text": "📤 Share", "url": share_url()}


def share_keyboard():
    return {"inline_keyboard": [[share_button()]]}

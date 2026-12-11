"""Public links. The VIP join URL is fixed; nothing else is an invite."""
import os

VIP_JOIN_URL = "https://t.me/+QFDj5yQOi14zOGI5"
JOIN_CTA = "Join VIP 👑 https://t.me/+QFDj5yQOi14zOGI5"
AXIOM_URL_DEFAULT = "https://axiom.trade/@d2op"
FOMO_URL_DEFAULT = "https://fomo.family/r/d2op"
JUP_TEMPLATE = "https://jup.ag/swap/SOL-{ca}"
PAGES_URL = "https://vonisthegoat.github.io/Meme-coin-scanner/"
FREE_CHAT_ID = "@MemeCoinLoungeFree"
VIP_CHAT_ID = "-1006049348166"


def axiom_url():
    return os.environ.get("AXIOM_REF_LINK", "").strip() or AXIOM_URL_DEFAULT


def fomo_url():
    return os.environ.get("FOMO_REF_LINK", "").strip() or FOMO_URL_DEFAULT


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


def buy_url(ca):
    tmpl = os.environ.get("BUY_LINK_TEMPLATE", "").strip() or JUP_TEMPLATE
    return tmpl.replace("{ca}", ca)


def fmt_money(x):
    return f"${x / 1000:,.0f}K" if x < 1_000_000 else f"${x / 1e6:,.2f}M"


def vip_keyboard(ca, chart_url=None):
    """Chart, Buy, RugCheck on one row; Axiom and Fomo on the next. Rows of 2 or 3."""
    row = []
    if chart_url:
        row.append({"text": "Chart", "url": chart_url})
    row.append({"text": "Buy", "url": buy_url(ca)})
    row.append({"text": "RugCheck", "url": f"https://rugcheck.xyz/tokens/{ca}"})
    rows = [row]
    refs = []
    ax, fo = axiom_url(), fomo_url()
    if ax:
        refs.append({"text": "🎁 Trade on Axiom", "url": ax})
    if fo:
        refs.append({"text": "📱 Trade on Fomo (10% off fees)", "url": fo})
    if refs:
        rows.append(refs[:2])
    return {"inline_keyboard": rows}

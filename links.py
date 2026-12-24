"""Public links. The VIP join URL is fixed; nothing else is an invite."""
import os
import re
from urllib.parse import quote

import templates

VIP_JOIN_URL = "https://t.me/+QFDj5yQOi14zOGI5"
JOIN_CTA = "Join VIP 👑 https://t.me/+QFDj5yQOi14zOGI5"
AXIOM_URL_DEFAULT = "https://axiom.trade/@d2op"
FOMO_URL_DEFAULT = "https://fomo.family/r/d2op"
AXIOM_REF_CODE = "d2op"
FOMO_REF_CODE = "d2op"
PUMP_BUTTON = "💊 Buy on Pump.fun"
_MINT_RE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_EVM_RE = re.compile(r"0x[a-fA-F0-9]{40}")
_REF_RE = re.compile(r"[A-Za-z0-9_]{1,32}")
# Public referral link. Override with PHANTOM_REFERRAL_URL. Not combined with a
# token page: Phantom's token deeplink does not document a referral parameter.
PHANTOM_REFERRAL_DEFAULT = "https://phantom.com/r/devtrades09"
PAGES_URL = "https://vonisthegoat.github.io/Meme-coin-scanner/"
FREE_CHAT_ID = "@MemeCoinLoungeFree"
# Deep link the free channel button opens. Payload is "trial".
TRIAL_BOT_USERNAME = "TweetCoinAlertsBot"
TRIAL_START_URL = f"https://t.me/{TRIAL_BOT_USERNAME}?start=trial"


def axiom_url():
    """Profile referral used in captions, not on the coin buttons."""
    return os.environ.get("AXIOM_REF_LINK", "").strip() or AXIOM_URL_DEFAULT


def fomo_url():
    """Profile referral used in captions, not on the coin buttons."""
    return os.environ.get("FOMO_REF_LINK", "").strip() or FOMO_URL_DEFAULT


def _mint(ca):
    if isinstance(ca, str) and _MINT_RE.fullmatch(ca):
        return ca
    return ""


def _evm(ca):
    if isinstance(ca, str) and _EVM_RE.fullmatch(ca):
        return ca.lower()
    return ""


def _chain_of(ca, chain=None, chart_url=None):
    raw = str(chain or "").strip().lower()
    if raw in ("solana", "bsc", "base", "ink"):
        return raw
    if isinstance(chart_url, str):
        low = chart_url.lower()
        for name in ("bsc", "base", "ink", "solana"):
            if f"dexscreener.com/{name}/" in low:
                return name
    if _evm(ca):
        return ""
    if _mint(ca):
        return "solana"
    return ""


def dexscreener_coin_url(ca, chain):
    chain = str(chain or "").lower()
    if chain == "solana":
        mint = _mint(ca)
        return f"https://dexscreener.com/solana/{mint}" if mint else ""
    addr = _evm(ca)
    if chain in ("bsc", "base", "ink") and addr:
        return f"https://dexscreener.com/{chain}/{addr}"
    return ""


def pancake_coin_url(ca):
    addr = _evm(ca)
    if not addr:
        return ""
    return f"https://pancakeswap.finance/swap?outputCurrency={addr}&chain=bsc"


def uniswap_coin_url(ca, chain="base"):
    addr = _evm(ca)
    chain = str(chain or "base").lower()
    if not addr or chain not in ("base", "ink"):
        return ""
    return f"https://app.uniswap.org/swap?outputCurrency={addr}&chain={chain}"


def ink_explorer_url(ca):
    addr = _evm(ca)
    if not addr:
        return ""
    return f"https://explorer.inkonchain.com/token/{addr}"


def gmgn_coin_url(ca, chain):
    chain = str(chain or "").lower()
    addr = _evm(ca)
    if chain in ("bsc", "base") and addr:
        return f"https://gmgn.ai/{chain}/token/{addr}"
    return ""


def axiom_evm_url(ca, chain):
    """Axiom token page for BSC/Base. Solana keeps axiom_coin_url."""
    addr = _evm(ca)
    chain = str(chain or "").lower()
    if not addr or chain not in ("bsc", "base", "ink"):
        return ""
    ref = _ref_code("AXIOM_REF_CODE", AXIOM_REF_CODE)
    axiom_chain = {"bsc": "bnb", "base": "base", "ink": "ink"}[chain]
    return f"https://axiom.trade/t/{addr}?chain={axiom_chain}&ref={ref}"


def goplus_coin_url(ca, chain):
    addr = _evm(ca)
    cid = {"bsc": "56", "base": "8453"}.get(str(chain or "").lower())
    if not addr or not cid:
        return ""
    return f"https://gopluslabs.io/token-security/{cid}/{addr}"


def _ref_code(env_name, default):
    raw = os.environ.get(env_name, "").strip()
    if raw and _REF_RE.fullmatch(raw):
        return raw
    return default


def _fomo_chain_slug(chain):
    """Fomo token pages use bnb for BSC, and base / solana as-is."""
    return {"solana": "solana", "bsc": "bnb", "base": "base", "ink": "ink"}.get(str(chain or "").lower(), "")


def _phantom_chain_slug(chain):
    """Phantom token pages use bnb for BNB Chain, matching phantom.com/tokens/bnb/{ca}."""
    return {"solana": "solana", "bsc": "bnb", "base": "base", "ink": "ink"}.get(str(chain or "").lower(), "")


def fomo_coin_url(ca, chain=None):
    """Token page. Fomo keeps ?ref= and passes that URL to the app."""
    resolved = _chain_of(ca, chain)
    slug = _fomo_chain_slug(resolved or ("solana" if _mint(ca) else ""))
    if not slug:
        return ""
    if slug == "solana":
        token = _mint(ca)
    else:
        token = _evm(ca)
    if not token:
        return ""
    ref = _ref_code("FOMO_REF_CODE", FOMO_REF_CODE)
    return f"https://fomo.family/tokens/{slug}/{token}?ref={ref}"


def axiom_coin_url(ca):
    """Per-token Axiom path with the ref on the query, not the @profile page."""
    mint = _mint(ca)
    if not mint:
        return ""
    ref = _ref_code("AXIOM_REF_CODE", AXIOM_REF_CODE)
    return f"https://axiom.trade/t/{mint}?ref={ref}"


def phantom_coin_url(ca, chain=None):
    """Phantom token page. A referral query is not part of this link."""
    resolved = _chain_of(ca, chain)
    slug = _phantom_chain_slug(resolved or ("solana" if _mint(ca) else ""))
    if not slug:
        return ""
    if slug == "solana":
        token = _mint(ca)
    else:
        token = _evm(ca)
    if not token:
        return ""
    return f"https://phantom.com/tokens/{slug}/{token}"


def pump_coin_url(ca):
    mint = _mint(ca)
    if not mint:
        return ""
    return f"https://pump.fun/coin/{mint}"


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


def button_icon_id(env_name):
    """Custom-emoji id for a button. Empty or non-numeric means no icon."""
    raw = os.environ.get(env_name, "").strip()
    return raw if raw.isdigit() else ""


def _with_icon(button, env_name):
    eid = button_icon_id(env_name)
    if not eid:
        return button
    button = dict(button)
    button["icon_custom_emoji_id"] = eid
    return button


def _buttons(markup):
    for row in (markup or {}).get("inline_keyboard") or []:
        for button in row:
            if isinstance(button, dict):
                yield button


def markup_has_icons(markup):
    return any(button.get("icon_custom_emoji_id") for button in _buttons(markup))


def markup_has_style(markup):
    return any(button.get("style") for button in _buttons(markup))


def _without(markup, key):
    rows = []
    for row in (markup or {}).get("inline_keyboard") or []:
        rows.append([
            {k: v for k, v in button.items() if k != key}
            for button in row if isinstance(button, dict)
        ])
    return {"inline_keyboard": rows}


def without_button_icons(markup):
    return _without(markup, "icon_custom_emoji_id")


def without_button_styles(markup):
    return _without(markup, "style")


def _buy_button(text, url, icon_env):
    button = {"text": text, "url": url}
    style = (templates.BUY_BUTTON_STYLE or "").strip()
    if style in ("success", "primary", "danger"):
        button["style"] = style
    return _with_icon(button, icon_env)


def trade_keyboard(ca, chart_url=None, tweet_url=None, include_share=False, chain=None):
    """Coin links, not profile pages. Share only when asked."""
    resolved = _chain_of(ca, chain, chart_url)
    if resolved in ("bsc", "base", "ink"):
        markup = _evm_keyboard(ca, resolved, chart_url, tweet_url)
        if include_share:
            markup["inline_keyboard"].append([share_button()])
        return markup
    rows = []
    buys = (
        (templates.BTN_FOMO, fomo_coin_url(ca), "FOMO_ICON_EMOJI_ID"),
        (templates.BTN_PHANTOM, phantom_coin_url(ca), "PHANTOM_ICON_EMOJI_ID"),
        (templates.BTN_AXIOM, axiom_coin_url(ca), "AXIOM_ICON_EMOJI_ID"),
    )
    for text, url, icon_env in buys:
        if url:
            rows.append([_buy_button(text, url, icon_env)])
    tools = []
    if chart_url:
        tools.append({"text": templates.BTN_CHART, "url": chart_url})
    if ca:
        tools.append({"text": templates.BTN_RUG, "url": f"https://rugcheck.xyz/tokens/{ca}"})
    if tools:
        rows.append(tools)
    if isinstance(tweet_url, str) and tweet_url.startswith("https://"):
        rows.append([{"text": templates.BTN_SOURCE, "url": tweet_url}])
    if include_share:
        rows.append([share_button()])
    return {"inline_keyboard": rows}


def vip_keyboard(ca, chart_url=None, tweet_url=None, chain=None):
    """Radar buttons. Each trade button opens this coin, not a profile page."""
    resolved = _chain_of(ca, chain, chart_url)
    if resolved in ("bsc", "base", "ink"):
        return _evm_keyboard(ca, resolved, chart_url, tweet_url)
    rows = []
    top = []
    fomo = fomo_coin_url(ca)
    phantom = phantom_coin_url(ca)
    if fomo:
        top.append(_buy_button("FOMO", fomo, "FOMO_ICON_EMOJI_ID"))
    if phantom:
        top.append(_buy_button("Phantom", phantom, "PHANTOM_ICON_EMOJI_ID"))
    if top:
        rows.append(top)
    axiom = axiom_coin_url(ca)
    if axiom:
        rows.append([_buy_button("Axiom", axiom, "AXIOM_ICON_EMOJI_ID")])
    pump = pump_coin_url(ca)
    if pump:
        # Own row so the full label is not squeezed beside another button.
        rows.append([_buy_button(PUMP_BUTTON, pump, "")])
    low = []
    if isinstance(chart_url, str) and chart_url.startswith("https://"):
        low.append({"text": templates.BTN_CHART, "url": chart_url})
    if _mint(ca):
        low.append({"text": templates.BTN_RUG, "url": f"https://rugcheck.xyz/tokens/{ca}"})
    if low:
        rows.append(low)
    if isinstance(tweet_url, str) and tweet_url.startswith("https://"):
        rows.append([{"text": templates.BTN_SOURCE, "url": tweet_url}])
    return {"inline_keyboard": rows}


def _evm_keyboard(ca, chain, chart_url=None, tweet_url=None):
    """BSC / Base / Ink buttons. Coin pages, matching the Solana buy set. Never emit Pump.fun."""
    rows = []
    top = []
    fomo = fomo_coin_url(ca, chain)
    phantom = phantom_coin_url(ca, chain)
    if fomo:
        top.append(_buy_button("FOMO", fomo, "FOMO_ICON_EMOJI_ID"))
    if phantom:
        top.append(_buy_button("Phantom", phantom, "PHANTOM_ICON_EMOJI_ID"))
    if top:
        rows.append(top)
    axiom = axiom_evm_url(ca, chain)
    if axiom:
        rows.append([_buy_button("Axiom", axiom, "AXIOM_ICON_EMOJI_ID")])
    swap_row = []
    if chain == "bsc":
        swap = pancake_coin_url(ca)
        if swap:
            swap_row.append(_buy_button("PancakeSwap", swap, ""))
    elif chain == "ink":
        swap = uniswap_coin_url(ca, "ink")
        if swap:
            swap_row.append(_buy_button("Uniswap", swap, ""))
    else:
        swap = uniswap_coin_url(ca)
        if swap:
            swap_row.append(_buy_button("Uniswap", swap, ""))
    if chain != "ink":
        gmgn = gmgn_coin_url(ca, chain)
        if gmgn:
            swap_row.append(_buy_button("GMGN", gmgn, ""))
    if swap_row:
        rows.append(swap_row)
    low = []
    dex = dexscreener_coin_url(ca, chain)
    chart = chart_url if isinstance(chart_url, str) and chart_url.startswith("https://") else dex
    if chart:
        low.append({"text": templates.BTN_CHART, "url": chart})
    if chain == "ink":
        explorer = ink_explorer_url(ca)
        if explorer:
            low.append({"text": "Explorer", "url": explorer})
    else:
        safety = goplus_coin_url(ca, chain)
        if safety:
            low.append({"text": "🛡️ GoPlus", "url": safety})
    if low:
        rows.append(low)
    if isinstance(tweet_url, str) and tweet_url.startswith("https://"):
        rows.append([{"text": templates.BTN_SOURCE, "url": tweet_url}])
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
    return {"text": templates.BTN_SHARE, "url": share_url()}


def share_keyboard():
    return {"inline_keyboard": [[share_button()]]}

"""All alert, teaser, milestone, and follow-up sentences. Edit the wording here."""

HALF = "BUY WITH ONLY HALF YOUR MONEY"
AUTO = "🤖 Auto Scan (automated, no human review)"
NFA = "Not financial advice, DYOR."
TAKE_PROFIT = "Take profit: +30–60%; sell at least half at +30%; on a runner sell most at +100%"
STOP = "Stop: about -25%"
HOLD = "Hold: about 15–30 minutes"

# First take-profit in the alert is +30%. Stop in the alert is about -25%.
TP_GAIN = 0.30
STOP_LOSS = -0.25

WHY = (
    "It's moving: {why}.",
    "Here's the move: {why}.",
    "What I'm seeing: {why}.",
)
LONG_STEADY = (
    "Long term: I'm {conf}% sure this coin is a longer hold. Steady buying and healthy liquidity.",
    "Long term: {conf}% sure, and it looks more like a longer hold than a flip.",
    "Long term: I'd call it a longer hold. I'm {conf}% sure.",
)
LONG_QUICK = (
    "Long term: I'm only {conf}% sure, so I'd treat this as a quick trade.",
    "Long term: {conf}% sure. Quick trade, not something to sit in.",
    "Long term: I'm {conf}% sure. In and out.",
)
DEX_SOURCE = (
    "Source: DexScreener scan, not an X post.",
    "Source: this one came from DexScreener, not from a tweet.",
    "Source: DexScreener, after X was quiet.",
)
FRESH_SOURCE = (
    "Source: fresh-coin scan (new pools, trending, DexScreener, graduations).",
    "Source: new Solana pools and graduations, not an X post.",
    "Source: fresh-coin scan. No X post on this one.",
)

SHARE_TEXT = "Free previews from Meme Coin Lounge"
FREE_CHANNEL_URL = "https://t.me/MemeCoinLoungeFree"

# Button labels. Keep these short so they fit on a phone.
BTN_FOMO = "🚀 FOMO • BUY HERE"
BTN_PHANTOM = "👻 PHANTOM • BUY HERE"
BTN_AXIOM = "⚡ AXIOM • BUY HERE"
BTN_CHART = "📊 Chart"
BTN_RUG = "🛡️ RugCheck"
BTN_SOURCE = "↗ Source"
BTN_SHARE = "📤 Share"
BTN_TRIAL = "Free 24h VIP trial"
# Mentioned in the caption, not on the button.
FOMO_FEE_NOTE = "Fomo: 10% off fees."
# Telegram button color: success (green), primary (blue), or danger (red). Empty = no color.
BUY_BUTTON_STYLE = "success"

MILESTONE_VIP = "🚀 Called it. ${sym} just hit {kind} ({pct:+.0f}%) from our call {ago}. {call_mc} → {now_mc}"
MILESTONE_FREE = (
    "🔓 That VIP call just did {kind}: ${sym} {call_mc} → {now_mc} ({pct:+.0f}%). "
    "VIP had it {ago} before this post. Join VIP 👑 to get the next one early"
)

TEASER = (
    "🔒 VIP just got a new call on {chain}.\n"
    "They got it {ago}.\n"
    "Safety checks passed{score}.\n"
    "Size right now: {bucket}.\n"
    "The contract stays in VIP until it runs.\n"
    "{cta}"
)

TP_TEXT = "🎯 ${sym} is up {pct:.0f}% from the call ({call_mc} → {now_mc}). That's the take-profit zone on the alert."
STOP_TEXT = "🛑 ${sym} is down {pct:.0f}% from the call ({call_mc} → {now_mc}). That's the stop on the alert."

ALL_TIME_TITLE = "All-time track record"

TRIAL_DM = "Here is your free 24-hour VIP trial. The link works once and expires in 24 hours:\n{url}"
TRIAL_ALREADY = "You already used your one free 24-hour VIP trial. Join VIP to keep the calls:\n{url}"
TRIAL_FULL = "Free 24-hour trials are full for today. Try again tomorrow, or join VIP:\n{url}"
TRIAL_OVER = "Your free 24-hour VIP trial is over. Join VIP to keep the calls:\n{url}"
TRIAL_ANNOUNCE = (
    "Free 24-hour VIP trial. One per person.\n"
    "Tap the button and open the link the bot sends you. It expires 24 hours after you join."
)

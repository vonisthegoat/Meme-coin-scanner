"""Keyword extraction and the free crypto-word list. No network."""
import re

# Case-insensitive, matched on word boundaries so "sol" does not hit "solar"
# and "sec" does not hit "secret". "$TICKER" is any cashtag of 2+ letters.
CRYPTO_PHRASES = (
    "meme coin",
    "meme-coin",
    "world liberty",
    "strategic reserve",
)
CRYPTO_WORDS = (
    "crypto",
    "bitcoin",
    "btc",
    "doge",
    "dogecoin",
    "memecoin",
    "coin",
    "token",
    "solana",
    "sol",
    "eth",
    "ethereum",
    "blockchain",
    "stablecoin",
    "wlfi",
    "sec",
    "etf",
    "mining",
    "wallet",
    "defi",
    "nft",
    "xrp",
)
# Asset names worth typing into DexScreener. Generic words like "coin" or
# "sec" still count as a crypto post, but they are useless as a pair search.
SEARCH_ASSETS = (
    "bitcoin",
    "btc",
    "doge",
    "dogecoin",
    "solana",
    "sol",
    "eth",
    "ethereum",
    "xrp",
    "melania",
    "wlfi",
)
CASHTAG = re.compile(r"(?<![A-Za-z0-9])\$([A-Za-z][A-Za-z0-9]{1,15})\b")
HASHTAG = re.compile(r"#([A-Za-z][A-Za-z0-9_]{1,30})\b")
QUOTED = re.compile(r'["“]([^"”]{2,40})["”]')
ALL_CAPS = re.compile(r"\b([A-Z]{3,15})\b")
CAP_WORD = re.compile(r"\b([A-Z][a-z]{2,20})\b")

# Ordinary words, plus the posters' names when they are not written as a ticker.
STOPWORDS = frozenset("""
a about after again all also am an and any are as at back be because been
before being between both but by can come could day did do does doing down
during each even ever every few for from further get go going good got had
has have having he her here hers herself him himself his how i if in into
is it its itself just know like made make many me more most my myself new
no nor not now of off on once only or other our ours ourselves out over own
people person really said say says she should so some still such take than
that the their theirs them themselves then there these they this those
through to too under until up very was we were what when where which while
who whom why will with would you your yours yourself
elon musk donald president america american today tonight breaking news
quoted quote almost anything big conclusion four general his lots moreover
one open same strong super
image video post view http https rt via amp the this that just
white house official true next many exactly interesting remember standing
from time year years week today
""".split())

MAX_KEYWORDS = 8
MAX_NARRATIVE_TERMS = 12


def repump_header(who):
    """Card line when a fresh post can pump a coin that already ran."""
    blob = str(who or "").lower()
    if "elon" in blob:
        return "🔁 RE-PUMP — Elon tweeted again"
    if "trump" in blob:
        return "🔁 RE-PUMP — Trump posted again"
    name = str(who or "").strip().lstrip("@") or "A big account"
    return f"🔁 RE-PUMP — {name} posted"


def strip_urls(text):
    return re.sub(r"https?://\S+", " ", text or "")


def visible_text(text):
    """Post text used for matching. URLs removed so a link path cannot false-hit."""
    text = strip_urls(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def is_image_only(scan_text):
    """No letters or digits left after stripping links. No OCR on pictures."""
    return not re.search(r"[A-Za-z0-9]", scan_text or "")


def _phrase_pattern(phrase):
    body = re.escape(phrase).replace(r"\-", r"[- ]").replace(r"\ ", r"\s+")
    return re.compile(r"\b" + body + r"\b", re.IGNORECASE)


_PHRASE_RES = tuple((p, _phrase_pattern(p)) for p in CRYPTO_PHRASES)
_WORD_RES = tuple((w, re.compile(r"\b" + re.escape(w) + r"\b", re.IGNORECASE)) for w in CRYPTO_WORDS)


def crypto_hit(text):
    """Return the matched term, or '' when the post is not about crypto."""
    scan = visible_text(text)
    if not scan:
        return ""
    if CASHTAG.search(scan):
        return "$TICKER"
    for phrase, pat in _PHRASE_RES:
        if pat.search(scan):
            return phrase
    for word, pat in _WORD_RES:
        if pat.search(scan):
            return word
    return ""


def is_crypto_post(text):
    return bool(crypto_hit(text))


def _clean(raw):
    kw = re.sub(r"\s+", " ", str(raw or "")).strip(" $#\"'.,:;!?()[]{}")
    if not kw or len(kw) > 40 or not re.search(r"[A-Za-z]", kw):
        return ""
    return kw


def _is_stop(kw):
    parts = [p for p in kw.lower().split() if p]
    return bool(parts) and all(p in STOPWORDS for p in parts)


def extract_keywords(text):
    """$TICKERS, hashtags, short quotes, ALL-CAPS and Capitalized words, minus stopwords.

    Tickers and hashtags are kept even when the word is also a name (so $ELON
    still searches). Plain words that are only the poster's name are dropped.
    """
    scan = visible_text(text)
    found = []

    def add(priority, raw, force=False):
        kw = _clean(raw)
        if not kw:
            return
        if not force and _is_stop(kw):
            return
        found.append((priority, kw))

    for m in CASHTAG.finditer(scan):
        add(0, m.group(1), force=True)
    for m in HASHTAG.finditer(scan):
        add(1, m.group(1).replace("_", " "), force=True)
    for m in QUOTED.finditer(scan):
        add(2, m.group(1))
    for m in ALL_CAPS.finditer(scan):
        add(3, m.group(1))
    for m in CAP_WORD.finditer(scan):
        add(4, m.group(1))
    for term in SEARCH_ASSETS:
        if re.search(r"\b" + re.escape(term) + r"\b", scan, re.I):
            add(5, term, force=True)

    found.sort(key=lambda item: item[0])
    out = []
    seen = set()
    for _pri, kw in found:
        key = kw.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(kw)
        if len(out) >= MAX_KEYWORDS:
            break
    return out


def _alnum(text):
    return re.sub(r"[^A-Za-z0-9]", "", str(text or ""))


def phrase_variants(phrase):
    """Joined, split, hyphen, and acronym forms of one phrase. Order is stable."""
    raw = _clean(phrase)
    if not raw:
        return []
    words = [w for w in re.split(r"[\s\-_]+", raw) if w]
    out = []
    seen = set()

    def add(item):
        item = _clean(item)
        if not item:
            return
        key = item.lower()
        if key in seen:
            return
        seen.add(key)
        out.append(item)

    add(raw)
    if len(words) >= 2:
        add("".join(words))
        add(" ".join(words))
        add("-".join(words))
        letters = "".join(w[0] for w in words if w and w[0].isalpha())
        if 2 <= len(letters) <= 8:
            add(letters.upper())
            add(letters.lower())
    compact = _alnum(raw)
    if compact and compact.lower() != raw.lower():
        add(compact)
    return out


def extract_narrative_terms(text):
    """Names, phrases, acronyms, and joined/split variants from a post.

    Extends extract_keywords with two- and three-word capitalized phrases and
    every phrase_variants form, so 'Neural Band' also yields NEURALBAND and NB.
    """
    scan = visible_text(text)
    found = []
    seen = set()

    def add(raw):
        for item in phrase_variants(raw):
            key = item.lower()
            if key in seen or _is_stop(item):
                continue
            seen.add(key)
            found.append(item)
            if len(found) >= MAX_NARRATIVE_TERMS:
                return True
        return False

    for kw in extract_keywords(scan):
        if add(kw):
            return found
    caps = re.findall(r"\b([A-Z][a-z]{2,20}(?:\s+[A-Z][a-z]{2,20}){1,2})\b", scan)
    for phrase in caps:
        if add(phrase):
            return found
    quoted = QUOTED.findall(scan)
    for phrase in quoted:
        if add(phrase):
            return found
    return found


def terms_match_token(sym, name, terms):
    """True when the ticker or name equals a term or one of its variants."""
    blob_sym = _alnum(sym).lower()
    blob_name = _alnum(name).lower()
    name_words = re.sub(r"[^A-Za-z0-9]+", " ", str(name or "")).strip().lower()
    for term in terms or []:
        for variant in phrase_variants(term) or [str(term)]:
            compact = _alnum(variant).lower()
            if not compact:
                continue
            if blob_sym == compact or blob_name == compact:
                return True
            if len(compact) >= 4 and (compact in blob_name or variant.lower() in name_words):
                return True
    return False

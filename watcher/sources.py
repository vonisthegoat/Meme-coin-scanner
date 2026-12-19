"""Elon via TwitterAPI.io when TWITTERAPI_IO_KEY works, otherwise fxtwitter.
Trump stays on trumpstruth RSS. Paid Elon reads are cached so the 60-second
watcher loop does not spend credits on every pass.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from keywords import is_image_only, visible_text
from net import get_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

ELON_URL = "https://api.fxtwitter.com/2/profile/elonmusk/statuses"
TRUMP_URL = "https://www.trumpstruth.org/feed?limit=10"

NS = {
    "truth": "https://truthsocial.com/ns",
    "dc": "http://purl.org/dc/elements/1.1/",
    "media": "http://search.yahoo.com/mrss/",
    "archive": "https://www.trumpstruth.org/rss-extensions",
}
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def _looks_like_image(url):
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    path = url.split("?", 1)[0].lower()
    return path.endswith(IMAGE_EXT)


def _first_image(media):
    """Photo URL, or a video thumbnail. Telegram cannot take the video file itself."""
    if not isinstance(media, dict):
        return ""
    for photo in media.get("photos") or []:
        if isinstance(photo, dict) and _looks_like_image(photo.get("url")):
            return photo["url"]
    for item in media.get("all") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "photo" and _looks_like_image(item.get("url")):
            return item["url"]
        if _looks_like_image(item.get("thumbnail_url")):
            return item["thumbnail_url"]
    return ""


def _html_text(raw):
    text = raw or ""
    text = re.sub(r"(?is)<script.*?>.*?</script>", " ", text)
    text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</p>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = (
        text.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&nbsp;", " ")
    )
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _meaningful(text):
    text = re.sub(r"(?i)\bview image\b", " ", text or "")
    return visible_text(text)


def _post(source, post_id, who, display, url, posted_at, image, kind, scan_source=None):
    scan = _meaningful(display if scan_source is None else scan_source)
    return {
        "source": source,
        "id": str(post_id),
        "who": who,
        "text": (display or "").strip(),
        "scan_text": scan,
        "url": url if isinstance(url, str) and url.startswith("https://") else "",
        "posted_at": posted_at,
        "image": image if _looks_like_image(image) else "",
        "kind": kind or "post",
        "image_only": is_image_only(scan),
    }


def _elon_one(row):
    if not isinstance(row, dict) or not row.get("id"):
        return None
    own = str(row.get("text") or "").strip()
    quote = row.get("quote") if isinstance(row.get("quote"), dict) else {}
    quoted = str(quote.get("text") or "").strip()
    # "Quoted:" is only a label on the alert. It is not part of the text we scan.
    scan_source = "\n".join(part for part in (own, quoted) if part)
    if own and quoted and quoted != own:
        display = own + "\n\nQuoted: " + quoted
    else:
        display = own or quoted
    image = _first_image(row.get("media")) or _first_image(quote.get("media"))
    who = "Elon Musk (repost)" if row.get("reposted_by") else "Elon Musk"
    if row.get("reposted_by"):
        kind = "repost"
    elif quoted:
        kind = "quote"
    else:
        kind = "post"
    url = row.get("url") or f"https://x.com/elonmusk/status/{row['id']}"
    ts = row.get("created_timestamp")
    posted_at = float(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None
    return _post("elon", row["id"], who, display, url, posted_at, image, kind, scan_source=scan_source)


def parse_elon(payload):
    """Parse a fxtwitter profile payload. Raises ValueError when the body is unusable."""
    if isinstance(payload, (bytes, str)):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("not an object")
    code = payload.get("code")
    if code not in (None, 200, "200"):
        raise ValueError(f"code {code}")
    results = payload.get("results")
    if not isinstance(results, list):
        raise ValueError("no results")
    posts = []
    for row in results:
        post = _elon_one(row)
        if post:
            posts.append(post)
    if results and not posts:
        raise ValueError("no posts parsed")
    return posts


def _xml_text(item, path):
    el = item.find(path, NS)
    if el is None or el.text is None:
        return ""
    return el.text.strip()


def _trump_image(item):
    for el in item.findall("media:content", NS):
        url = el.get("url") or ""
        medium = (el.get("medium") or "").lower()
        if medium == "image" or _looks_like_image(url):
            if url.startswith("https://"):
                return url
        thumb = el.find("media:thumbnail", NS)
        if thumb is not None and _looks_like_image(thumb.get("url")):
            return thumb.get("url")
    return ""


def _trump_one(item):
    original_id = _xml_text(item, "truth:originalId")
    guid = _xml_text(item, "guid") or (item.findtext("link") or "").strip()
    post_id = original_id or guid
    if not post_id:
        return None
    removed = _xml_text(item, "archive:removed").lower() == "true"
    desc = _html_text(item.findtext("description") or "")
    title = _html_text(item.findtext("title") or "")
    body = _meaningful(desc)
    if not body and not re.match(r"(?i)(image|video) post from\b", _meaningful(title)):
        body = _meaningful(title)
    # Keep a readable version of the description, including a news link if that is the post.
    display = desc.strip() if _meaningful(desc) else body
    url = _xml_text(item, "truth:originalUrl") or (item.findtext("link") or "").strip()
    kind = _xml_text(item, "archive:postType") or "post"
    posted_at = None
    raw_date = (item.findtext("pubDate") or "").strip()
    if raw_date:
        try:
            posted_at = parsedate_to_datetime(raw_date).timestamp()
        except (TypeError, ValueError, IndexError, OverflowError):
            posted_at = None
    post = _post("trump", post_id, "Donald Trump", display, url, posted_at, _trump_image(item), kind)
    post["removed"] = removed
    if kind.lower() in ("reblog", "repost"):
        post["who"] = "Donald Trump (repost)"
    return post


def parse_trump(xml_text):
    """Parse the trumpstruth RSS feed. Raises ValueError when the XML is unusable."""
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise ValueError("bad xml") from exc
    channel = root.find("channel")
    if channel is None:
        raise ValueError("no channel")
    posts = []
    for item in channel.findall("item"):
        post = _trump_one(item)
        if post:
            posts.append(post)
    return posts


_PAID_ELON = {"ts": 0.0, "posts": None}


def _elon_from_paid(tweet):
    """Map a normalized TwitterAPI.io tweet onto the watcher post shape."""
    if not isinstance(tweet, dict) or not tweet.get("id"):
        return None
    own = str(tweet.get("own_text") or tweet.get("text") or "").strip()
    quoted = tweet.get("quoted_tweet") if isinstance(tweet.get("quoted_tweet"), dict) else {}
    quoted_text = str(quoted.get("own_text") or quoted.get("text") or "").strip()
    scan_source = "\n".join(part for part in (own, quoted_text) if part)
    if own and quoted_text and quoted_text != own:
        display = own + "\n\nQuoted: " + quoted_text
    else:
        display = own or quoted_text
    if tweet.get("is_retweet"):
        kind = "repost"
        who = "Elon Musk (repost)"
    elif quoted_text:
        kind = "quote"
        who = "Elon Musk"
    else:
        kind = "post"
        who = "Elon Musk"
    url = tweet.get("url") or f"https://x.com/elonmusk/status/{tweet['id']}"
    ts = tweet.get("created_timestamp")
    posted_at = float(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None
    return _post("elon", tweet["id"], who, display, url, posted_at, "", kind, scan_source=scan_source)


def parse_twitterapi_elon(tweets):
    posts = []
    for tweet in tweets or []:
        post = _elon_from_paid(tweet)
        if post:
            posts.append(post)
    return posts


def _fetch_elon_twitterapi():
    """Return (posts, error). posts is None when the free fxtwitter path should run."""
    try:
        import twitterapi_client
    except Exception:
        return None, None
    if not twitterapi_client.key_configured():
        twitterapi_client.warn(
            lambda msg: print(msg, flush=True),
            "TwitterAPI.io skipped: TWITTERAPI_IO_KEY is unset; falling back to fxtwitter",
        )
        return None, None
    now = time.time()
    cached = _PAID_ELON.get("posts")
    age = now - float(_PAID_ELON.get("ts") or 0)
    if cached is not None and age < twitterapi_client.watcher_interval_sec():
        return list(cached), None
    tweets, err, fallback = twitterapi_client.account_tweets(
        "elonmusk", printer=lambda msg: print(msg, flush=True),
    )
    if fallback or tweets is None:
        twitterapi_client.warn(
            lambda msg: print(msg, flush=True),
            f"TwitterAPI.io Elon fetch unavailable ({twitterapi_client.redact(err)}); falling back to fxtwitter",
        )
        return None, err
    posts = parse_twitterapi_elon(tweets)
    _PAID_ELON["ts"] = now
    _PAID_ELON["posts"] = posts
    return posts, None


def fetch_elon():
    """Return (posts, error). TwitterAPI.io first, then the free fxtwitter feed."""
    paid, _paid_err = _fetch_elon_twitterapi()
    if paid is not None:
        return paid, None
    body, err = get_text(ELON_URL, tries=3, timeout=15)
    if err:
        return None, err
    try:
        return parse_elon(body), None
    except (ValueError, json.JSONDecodeError) as exc:
        return None, f"parse {type(exc).__name__}"


def fetch_trump():
    body, err = get_text(TRUMP_URL, tries=3, timeout=15, headers={"Accept": "application/rss+xml, application/xml, */*"})
    if err:
        return None, err
    try:
        return parse_trump(body), None
    except ValueError as exc:
        return None, f"parse {exc}"


def iso_time(ts):
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return "time unknown"
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d %b %Y %H:%M UTC")

"""Offline TwitterAPI.io parsing, credit bounds, and automatic fallback. No network."""
import json
import os
import sys
import time

import requests

import narratives
import scanner
import twitterapi_client as tapi

CA = "38M2z4UCfZEkUHFzD48vhKQhFhNyRGto8pZbLjNipump"
KEY = "test-twitterapi-key-do-not-log"

SEARCH_PAYLOAD = {
    "tweets": [
        {
            "id": "9001",
            "url": "https://x.com/whale/status/9001",
            "text": f"CA: {CA} https://pump.fun/coin/{CA}",
            "createdAt": "Fri Dec 18 12:00:00 +0000 2026",
            "likeCount": 40,
            "retweetCount": 9,
            "viewCount": 12000,
            "author": {
                "id": "u1",
                "userName": "whale",
                "name": "Whale",
                "followers": 51000,
                "isBlueVerified": True,
            },
            "entities": {
                "urls": [{"expanded_url": f"https://pump.fun/coin/{CA}"}],
            },
            "quoted_tweet": {
                "id": "8001",
                "text": "quoted contract mention",
                "createdAt": "Fri Dec 18 11:00:00 +0000 2026",
                "author": {"userName": "quoted", "followers": 12},
            },
        }
    ],
    "has_next_page": False,
    "next_cursor": "",
}

LAST_TWEETS_PAYLOAD = {
    "status": "success",
    "data": {
        "tweets": [
            {
                "id": "7001",
                "url": "https://twitter.com/elonmusk/status/7001",
                "text": "hello $DOGE",
                "createdAt": "Fri Dec 18 15:04:05 +0000 2026",
                "likeCount": 100,
                "retweetCount": 20,
                "viewCount": 999000,
                "author": {
                    "id": "elon",
                    "userName": "elonmusk",
                    "followers": 200000000,
                    "isBlueVerified": True,
                },
                "quoted_tweet": {"id": "6999", "text": "bitcoin looks ready"},
            }
        ]
    },
    "has_next_page": False,
    "next_cursor": "",
}


class FakeResp:
    def __init__(self, status, payload=None, text=None):
        self.status_code = status
        self._payload = payload
        if text is not None:
            self.text = text
        elif payload is not None:
            self.text = json.dumps(payload)
        else:
            self.text = ""

    def json(self):
        if self._payload is None:
            raise ValueError("bad json")
        return self._payload


def _reset():
    tapi.reset_run()
    tapi.PAID_SCANNER_PAUSED = False
    os.environ.pop("TWITTERAPI_IO_KEY", None)
    os.environ.pop("TWITTERAPI_ENABLED", None)
    os.environ.pop("X_BEARER_TOKEN", None)
    os.environ.pop("X_API_KEY", None)
    os.environ.pop("X_API_SECRET", None)
    os.environ.pop("TWITTERAPI_PAGES", None)
    os.environ.pop("TWITTERAPI_ACCOUNT_EVERY", None)
    scanner.X_HITS.clear()
    scanner.X_META.clear()
    scanner.X_CATALYSTS.clear()


def _enable_paid_key():
    os.environ["TWITTERAPI_IO_KEY"] = KEY


def test_parse_advanced_search_and_last_tweets():
    search = tapi.tweets_from_payload(SEARCH_PAYLOAD)
    assert len(search) == 1
    tweet = search[0]
    assert tweet["text"].startswith("CA:")
    assert "quoted contract mention" in tweet["text"]
    assert tweet["handle"] == "whale"
    assert tweet["views"] == 12000
    assert tweet["likes"] == 40
    assert tweet["reposts"] == 9
    assert tweet["author"]["followers"] == 51000
    assert tweet["url"] == "https://x.com/whale/status/9001"
    assert tweet["created_timestamp"]
    assert tweet["quoted_tweet"]["id"] == "8001"
    last = tapi.tweets_from_payload(LAST_TWEETS_PAYLOAD)
    assert last[0]["handle"] == "elonmusk"
    assert last[0]["views"] == 999000
    assert last[0]["url"].startswith("https://x.com/elonmusk/status/7001")
    assert last[0]["quoted_tweet"]["text"] == "bitcoin looks ready"
    scanner.X_HITS.clear()
    scanner.X_META.clear()
    mints = scanner.mints_from_tweets(search, tapi.users_from_tweets(search))
    assert mints == [CA]
    meta = scanner.X_META[CA]
    assert meta["handle"] == "whale"
    assert meta["views"] == 12000
    assert meta["followers"] == 51000
    age = scanner.tweet_age_minutes(tweet, now=scanner.datetime.fromtimestamp(tweet["created_timestamp"] + 120, scanner.timezone.utc))
    assert age is not None and 1.5 < age < 2.5


def test_search_sends_latest_and_api_key_header():
    _reset()
    _enable_paid_key()
    seen = []

    def getter(url, params=None, headers=None, timeout=None):
        seen.append((url, dict(params or {}), dict(headers or {})))
        if "last_tweets" in url:
            return FakeResp(200, LAST_TWEETS_PAYLOAD)
        return FakeResp(200, SEARCH_PAYLOAD)

    tweets, err, fallback = tapi.search_tweets("pump.fun", getter=getter, lookback=False)
    assert err is None and fallback is False
    assert tweets[0]["id"] == "9001"
    assert seen[0][0] == tapi.SEARCH_URL
    assert seen[0][1]["queryType"] == "Latest"
    assert seen[0][1]["query"] == "pump.fun"
    assert seen[0][2]["X-API-Key"] == KEY
    rows, err, fallback = tapi.account_tweets("elonmusk", getter=getter)
    assert err is None and rows[0]["handle"] == "elonmusk"
    assert any(item[0] == tapi.LAST_TWEETS_URL and item[1]["userName"] == "elonmusk" for item in seen)
    _reset()


def test_missing_key_falls_back_without_calling_network():
    _reset()
    calls = []

    def getter(*_a, **_k):
        calls.append(1)
        raise AssertionError("network should not run without a key")

    logs = []
    tweets, err, fallback = tapi.search_tweets("anything", getter=getter, printer=logs.append)
    assert tweets is None and fallback is True and err == "missing key"
    assert calls == []
    assert logs and KEY not in "".join(logs)
    assert scanner.x_hook({}) == []
    _reset()


def _fallback_status(status, text):
    _reset()
    _enable_paid_key()
    logs = []

    def getter(url, params=None, headers=None, timeout=None):
        return FakeResp(status, {"message": text}, text=text)

    tweets, err, fallback = tapi.search_tweets("pump.fun", getter=getter, printer=logs.append, lookback=False)
    assert tweets is None and fallback is True
    blob = " ".join(logs) + " " + str(err)
    assert KEY not in blob
    assert "falling back" in " ".join(logs).lower() or tapi.unavailable_reason()
    return err


def test_fallback_on_402_out_of_credits():
    err = _fallback_status(402, "Credits is not enough.Please recharge")
    assert "402" in err or "credit" in err.lower()
    _reset()


def test_fallback_on_429():
    err = _fallback_status(429, "Too Many Requests")
    assert "429" in err
    _reset()


def test_fallback_on_401_and_403():
    assert "401" in _fallback_status(401, "API key is invalid")
    _reset()
    assert "403" in _fallback_status(403, "API key required")
    _reset()


def test_fallback_on_network_error():
    _reset()
    _enable_paid_key()
    logs = []
    orig_sleep = tapi.time.sleep
    tapi.time.sleep = lambda _s: None

    def getter(*_a, **_k):
        raise requests.RequestException("boom " + KEY)

    try:
        tweets, err, fallback = tapi.search_tweets("pump.fun", getter=getter, printer=logs.append, lookback=False)
    finally:
        tapi.time.sleep = orig_sleep
    assert tweets is None and fallback is True
    blob = " ".join(logs) + " " + str(err)
    assert KEY not in blob
    assert "RequestException" in str(err) or "network" in tapi.unavailable_reason()
    _reset()


def test_x_hook_uses_paid_tweets_then_falls_back_to_official_x():
    _reset()
    scanner.X_SEARCH_ENABLED = True
    _enable_paid_key()
    os.environ["TWITTERAPI_ACCOUNT_EVERY"] = "48"

    def getter(url, params=None, headers=None, timeout=None):
        assert headers["X-API-Key"] == KEY
        if "last_tweets" in url:
            return FakeResp(200, {"status": "success", "data": {"tweets": []}})
        return FakeResp(200, SEARCH_PAYLOAD)

    orig_get = tapi.SESSION.get
    orig_sleep = tapi.time.sleep
    tapi.SESSION.get = getter
    tapi.time.sleep = lambda _s: None
    scanner.T0 = time.time()
    try:
        state = {"twitterapi_account_tick": 1}
        mints = scanner.x_hook({}, state)
        assert mints == [CA]
        assert scanner.X_META[CA]["handle"] == "whale"
        # Paid failure falls back to the official recent-search mock.
        tapi.reset_run()

        def fail(url, params=None, headers=None, timeout=None):
            return FakeResp(402, {"message": "Credits is not enough"}, text="Credits is not enough")

        tapi.SESSION.get = fail
        calls = []

        def fake_x_get(url, token, params):
            calls.append(url)
            return {
                "data": [{
                    "id": "501",
                    "text": f"CA: {CA}",
                    "public_metrics": {"impression_count": 5000},
                }],
                "includes": {"users": []},
            }, None

        orig_x_get, orig_cred = scanner.x_get, scanner.x_credentials
        scanner.x_get = fake_x_get
        scanner.x_credentials = lambda: ("bearer", "")
        try:
            scanner.X_HITS.clear()
            scanner.X_META.clear()
            assert scanner.x_hook({}, {}) == [CA]
            assert calls and all(item.endswith("/2/tweets/search/recent") for item in calls)
        finally:
            scanner.x_get = orig_x_get
            scanner.x_credentials = orig_cred
    finally:
        tapi.SESSION.get = orig_get
        tapi.time.sleep = orig_sleep
        scanner.X_SEARCH_ENABLED = False
        _reset()


def test_narrative_search_falls_back_when_paid_api_fails():
    _reset()
    _enable_paid_key()
    orig_get = tapi.SESSION.get
    tapi.SESSION.get = lambda *a, **k: FakeResp(429, {"message": "slow down"}, text="Too Many Requests")
    try:
        state = {}
        rows = narratives._scanner_x_search(scanner, state, narratives.NARRATIVE_QUERIES[:1], time.time())
        assert rows == []
    finally:
        tapi.SESSION.get = orig_get
        _reset()


def test_watcher_elon_falls_back_to_fxtwitter_on_paid_failure():
    _reset()
    _enable_paid_key()
    watch_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watcher")
    if watch_dir not in sys.path:
        sys.path.insert(0, watch_dir)
    import sources

    sources._PAID_ELON["ts"] = 0
    sources._PAID_ELON["posts"] = None
    orig_get = tapi.SESSION.get
    orig_text = sources.get_text
    tapi.SESSION.get = lambda *a, **k: FakeResp(402, {"message": "Credits is not enough"}, text="Credits is not enough")
    fx = {
        "code": 200,
        "results": [{
            "id": "100",
            "text": "hello $DOGE",
            "url": "https://x.com/elonmusk/status/100",
            "created_timestamp": 1700000000,
            "media": {},
        }],
    }
    sources.get_text = lambda *a, **k: (json.dumps(fx), None)
    try:
        posts, err = sources.fetch_elon()
        assert err is None
        assert posts[0]["id"] == "100"
        assert posts[0]["source"] == "elon"
    finally:
        tapi.SESSION.get = orig_get
        sources.get_text = orig_text
        sources._PAID_ELON["posts"] = None
        _reset()


def test_watcher_parses_paid_elon_tweets():
    watch_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watcher")
    if watch_dir not in sys.path:
        sys.path.insert(0, watch_dir)
    import sources

    posts = sources.parse_twitterapi_elon(tapi.tweets_from_payload(LAST_TWEETS_PAYLOAD))
    assert posts[0]["id"] == "7001"
    assert "bitcoin looks ready" in posts[0]["scan_text"]
    assert posts[0]["kind"] == "quote"
    assert posts[0]["url"].startswith("https://x.com/")


def test_credit_defaults_and_workflow_secret():
    _reset()
    assert tapi.pages_per_query() == 1
    assert tapi.lookback_minutes() == 40
    assert tapi.account_every() == 3
    assert tapi.key_accounts() == ["elonmusk"]
    scan = open(".github/workflows/scan.yml").read()
    watch = open(".github/workflows/watcher.yml").read()
    gated = "TWITTERAPI_IO_KEY: ${{ vars.TWITTERAPI_ENABLED != 'false' && secrets.TWITTERAPI_IO_KEY || '' }}"
    assert gated in scan
    assert gated in watch
    assert "vars.TWITTERAPI_ENABLED != 'false'" in scan
    assert "vars.TWITTERAPI_ENABLED != 'false'" in watch
    assert "TWITTERAPI_ENABLED: ${{ vars.TWITTERAPI_ENABLED }}" in scan
    assert "TWITTERAPI_ENABLED: ${{ vars.TWITTERAPI_ENABLED }}" in watch
    assert "secrets.TWITTERAPI_IO_KEY" in scan
    assert "secrets.TWITTERAPI_IO_KEY" in watch
    assert "cron:" in scan
    assert scanner.DEX_FALLBACK_EMPTY_SCANS == 3
    assert scanner.DEX_FALLBACK_CANDIDATES == 250
    assert scanner.X_PAGES_PER_RUN == 2
    assert narratives.QUERIES_PER_SCAN == 2
    q = tapi.with_lookback("pump.fun -is:retweet", now=1_700_000_000)
    assert "since_time:" in q and len(q) <= 512
    _reset()


def test_redact_never_keeps_the_key():
    _reset()
    os.environ["TWITTERAPI_IO_KEY"] = KEY
    assert KEY not in tapi.redact(f"failed with {KEY} and X-API-Key: {KEY}")
    _reset()


def test_paid_scanner_paused_after_shutdown():
    import importlib
    importlib.reload(tapi)
    os.environ["TWITTERAPI_IO_KEY"] = KEY
    os.environ["TWITTERAPI_ENABLED"] = "true"
    assert tapi.PAID_SCANNER_PAUSED is True
    assert tapi.key_configured() is False
    assert tapi.api_key() == ""
    assert 410 in tapi.FALLBACK_STATUSES
    os.environ.pop("TWITTERAPI_IO_KEY", None)
    os.environ.pop("TWITTERAPI_ENABLED", None)
    _reset()


if __name__ == "__main__":
    test_parse_advanced_search_and_last_tweets()
    test_search_sends_latest_and_api_key_header()
    test_missing_key_falls_back_without_calling_network()
    test_fallback_on_402_out_of_credits()
    test_fallback_on_429()
    test_fallback_on_401_and_403()
    test_fallback_on_network_error()
    test_x_hook_uses_paid_tweets_then_falls_back_to_official_x()
    test_narrative_search_falls_back_when_paid_api_fails()
    test_watcher_elon_falls_back_to_fxtwitter_on_paid_failure()
    test_watcher_parses_paid_elon_tweets()
    test_credit_defaults_and_workflow_secret()
    test_redact_never_keeps_the_key()
    test_paid_scanner_paused_after_shutdown()
    print("twitterapi tests ok")

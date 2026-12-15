"""Small HTTP helper. Retries blips. Never logs a Telegram token."""
import os
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; meme-scanner/1.0)", "Accept": "application/json"}
SESSION = requests.Session()
SESSION.headers.update(UA)


def redact(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if token and text:
        return str(text).replace(token, "***")
    return str(text or "")


def get_text(url, tries=3, timeout=15, params=None, headers=None):
    """GET text. Retries 429, 5xx, and connection errors with backoff.

    Returns (text, error). error is None on HTTP 200.
    """
    err = "no response"
    for i in range(tries):
        try:
            r = SESSION.get(url, timeout=timeout, params=params, headers=headers)
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                if i < tries - 1:
                    print(f"[http] attempt {i + 1}/{tries} {err}; retrying", flush=True)
                    time.sleep(1.5 * (2 ** i))
                    continue
                return None, err
            if r.status_code != 200:
                return None, f"HTTP {r.status_code}"
            return r.text, None
        except requests.RequestException:
            err = "RequestException"
            if i < tries - 1:
                print(f"[http] attempt {i + 1}/{tries} {err}; retrying", flush=True)
                time.sleep(1.0 * (i + 1))
    return None, err


def post_json(url, payload, timeout=8):
    """One POST. Caller walks fallback hosts. Returns (data, error)."""
    try:
        r = SESSION.post(url, json=payload, timeout=timeout)
    except requests.RequestException:
        return None, "RequestException"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    try:
        return r.json(), None
    except ValueError:
        return None, "bad json"

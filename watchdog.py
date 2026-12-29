#!/usr/bin/env python3
"""Restart the scan loop when state.json last_run is more than 12 minutes old.

Heartbeat lines go to the Actions log only. The only Telegram message is a
private note to the VIP channel creator, and only after a restart actually
happens. Channel ids are never used as the destination.
"""
import base64
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import links

STALE_SECONDS = 12 * 60
# Same free-channel id trial.py uses when it reads admin rights. Never a DM target.
FREE_CHAT_NUMERIC = "-1005624075350"


def log(*parts):
    print("heartbeat:", *parts, flush=True)


def parse_last_run(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def needs_restart(last_run, now, limit=STALE_SECONDS):
    """True when last_run is missing, unreadable, or more than `limit` seconds old."""
    dt = parse_last_run(last_run)
    if dt is None:
        return True
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return (now - dt).total_seconds() > limit


def load_last_run(path="state.json"):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data.get("last_run")


def creator_user_id(members):
    if not isinstance(members, list):
        return None
    for member in members:
        if not isinstance(member, dict) or member.get("status") != "creator":
            continue
        user = member.get("user") or {}
        uid = user.get("id")
        if isinstance(uid, bool) or not isinstance(uid, int):
            continue
        return uid
    return None


def safe_owner_id(user_id, blocked):
    """A private user id. Channel ids and non-positive ids are not safe."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        return None
    blocked_ids = {str(item).strip() for item in blocked if str(item).strip()}
    if str(user_id) in blocked_ids:
        return None
    return user_id


def blocked_chats():
    return [
        os.environ.get("TELEGRAM_CHAT_ID", ""),
        links.FREE_CHAT_ID,
        FREE_CHAT_NUMERIC,
    ]


def _token():
    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""


def gh(method, path, body=None):
    token = _token()
    if not token:
        return None, "no token"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        "https://api.github.com" + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "meme-scanner-watchdog",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode()
            return (json.loads(raw) if raw else {}), ""
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}"
    except Exception as exc:
        return None, type(exc).__name__


def tg(token, method, payload):
    url = f"https://api.telegram.org/bot{token}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode())
    except Exception as exc:
        return False, {}, type(exc).__name__
    if isinstance(body, dict) and body.get("ok"):
        return True, body.get("result"), ""
    return False, {}, "telegram error"


def notify_owner():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    vip = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not vip:
        log("owner DM skipped, no bot token or VIP chat to look up the creator")
        return
    ok, result, err = tg(token, "getChatAdministrators", {"chat_id": vip})
    if not ok:
        log("owner DM skipped, could not read VIP admins", err)
        return
    owner = safe_owner_id(creator_user_id(result), blocked_chats())
    if owner is None:
        log("owner DM skipped, no safe owner chat id")
        return
    text = (
        "Scanner watchdog restarted the GitHub Actions scan loop because "
        "state.json last_run was more than 12 minutes old. "
        "This note goes only to the VIP channel owner."
    )
    sent, _result, send_err = tg(token, "sendMessage", {
        "chat_id": owner,
        "text": text,
        "disable_web_page_preview": True,
    })
    if sent:
        log("told the VIP channel owner the loop was restarted")
    else:
        log("owner DM failed", send_err)


def scan_run_id(run):
    """Id of a scan.yml run. Repo-wide lists also contain the watchdog, which must stay."""
    if not isinstance(run, dict):
        return None
    run_id = run.get("id")
    if isinstance(run_id, bool) or not run_id:
        return None
    path = str(run.get("path") or "")
    if path.endswith("scan.yml"):
        return run_id
    if not path and run.get("name") == "scan":
        return run_id
    return None


def refresh_local_state(path="state.json"):
    """Replace the checkout's state.json with main's copy. The job checks out once."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo or "/" not in repo:
        return
    payload, err = gh("GET", f"/repos/{repo}/contents/state.json?ref=main")
    if err or not isinstance(payload, dict):
        log("state refresh skipped", err or "bad payload")
        return
    content = payload.get("content")
    if payload.get("encoding") != "base64" or not isinstance(content, str):
        log("state refresh skipped", "unexpected payload")
        return
    try:
        raw = base64.b64decode(content)
        json.loads(raw)
    except (ValueError, TypeError):
        log("state refresh skipped", "unreadable")
        return
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(raw)
        os.replace(tmp, path)
    except OSError:
        log("state refresh skipped", "write failed")


def spare_healthy_scan(run, last_run, now, sha=None):
    """True while last_run is fresh. Never cancel a live loop just because main moved.

    The watchdog checks out once and then runs for hours. Scan loops restart on
    newer state commits, so their head SHA often differs from this job's SHA
    even while last_run is only a few minutes old. Cancelling those runs caused
    the missed-scan gaps.
    """
    return not needs_restart(last_run, now)


def _scan_runs(repo):
    """In-progress and waiting scan runs.

    The workflow-file list with status=in_progress sometimes comes back empty
    while the run is still in progress. The repo-wide list still shows it.
    """
    queries = (
        f"/repos/{repo}/actions/runs?status=in_progress&per_page=50",
        f"/repos/{repo}/actions/workflows/scan.yml/runs?status=in_progress&per_page=20",
        f"/repos/{repo}/actions/workflows/scan.yml/runs?status=queued&per_page=20",
        f"/repos/{repo}/actions/workflows/scan.yml/runs?status=pending&per_page=20",
        f"/repos/{repo}/actions/workflows/scan.yml/runs?status=waiting&per_page=20",
    )
    found = []
    seen = set()
    for path in queries:
        payload, err = gh("GET", path)
        if err or not isinstance(payload, dict):
            log("could not list scan runs", err or "bad payload")
            continue
        for run in payload.get("workflow_runs") or []:
            run_id = scan_run_id(run)
            if run_id is None or run_id in seen:
                continue
            seen.add(run_id)
            found.append(run)
    return found


def restart_scan(last_run=None, now=None):
    """Cancel wedged scans. A fresh scan on this commit stays. Dispatch only when stale."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo or "/" not in repo:
        log("GITHUB_REPOSITORY missing")
        return False
    if now is None:
        now = datetime.now(timezone.utc)
    fresh = not needs_restart(last_run, now)
    for run in _scan_runs(repo):
        run_id = scan_run_id(run)
        if spare_healthy_scan(run, last_run, now):
            log(f"leaving scan run {run_id} alone (fresh last_run on this commit)")
            continue
        _result, cancel_err = gh("POST", f"/repos/{repo}/actions/runs/{run_id}/cancel")
        if cancel_err:
            log(f"cancel {run_id} failed", cancel_err)
        else:
            log(f"cancelled scan run {run_id}")
    if fresh:
        log("last_run is fresh, not dispatching another scan")
        return True
    _result, dispatch_err = gh(
        "POST",
        f"/repos/{repo}/actions/workflows/scan.yml/dispatches",
        {"ref": "main"},
    )
    if dispatch_err:
        log("dispatch failed", dispatch_err)
        return False
    log("dispatched a fresh scan")
    return True


def recently_dispatched(path="/tmp/meme-scanner-watchdog-dispatch", wait=20 * 60):
    """True when this runner already asked for a restart in the last `wait` seconds."""
    try:
        return time.time() - os.path.getmtime(path) < wait
    except OSError:
        return False


def mark_dispatched(path="/tmp/meme-scanner-watchdog-dispatch"):
    try:
        with open(path, "w") as handle:
            handle.write("1")
    except OSError:
        pass


def main():
    refresh_local_state()
    now = datetime.now(timezone.utc)
    last = load_last_run()
    if not needs_restart(last, now):
        # Older commits sit on the old concurrency group and commit nothing.
        # Cancel those. A scan on this commit with a fresh last_run stays up.
        if (os.environ.get("GITHUB_SHA") or "").strip():
            restart_scan(last, now)
        age = (now - parse_last_run(last)).total_seconds()
        log(f"fresh last_run={last} age={age:.0f}s")
        return 0
    if recently_dispatched():
        log(f"stale last_run={last!r}, restart already requested")
        return 0
    log(f"stale last_run={last!r}, restarting the scan loop")
    dispatched = restart_scan(last, now)
    if dispatched:
        mark_dispatched()
        notify_owner()
    return 0 if dispatched else 1


if __name__ == "__main__":
    raise SystemExit(main())

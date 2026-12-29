#!/usr/bin/env python3
"""Watch the free scan loop and file a GitHub issue when it stays unhealthy.

Heartbeat lines go to the Actions log only. Health never goes to Telegram.
The VIP and free channels only get coin calls.

Self-repair stays the existing cheap path: if last_run is more than 12 minutes
old, cancel the wedged scan and dispatch a fresh one. A separate health pass
opens or updates one `scanner-health` issue when:
  (a) last_run is more than about 30 minutes old
  (b) the most recent completed scan runs failed
  (c) the same API keeps failing in scan_health for a sustained stretch
  (d) no Telegram coin call has landed for 48 hours
The issue is closed automatically once every check is clear.
"""
import base64
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

STALE_SECONDS = 12 * 60
HEALTH_STALE_SECONDS = 30 * 60
NO_CALL_SECONDS = 48 * 3600
API_FAIL_PASSES = 7
API_FAIL_SECONDS = 30 * 60
FAILED_RUNS_NEEDED = 2
HEALTH_LABEL = "scanner-health"
HEALTH_TITLE = "Scanner health"
FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
SKIP_CONCLUSIONS = frozenset({"cancelled", "skipped", "neutral", "stale", ""})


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


def load_state(path="state.json"):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_last_run(path="state.json"):
    return load_state(path).get("last_run")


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
    """Replace the checkout's state.json with main's copy. The job checks out once.

    The contents API refuses files over 1 MB, and state.json is larger than that.
    A failed refresh used to leave a hours-old last_run in the checkout, so the
    watchdog cancelled a live scan about every 20 minutes. Use git show instead.
    """
    import subprocess
    try:
        subprocess.run(
            ["git", "fetch", "--depth=1", "origin", "main"],
            check=True, timeout=25, capture_output=True,
        )
        raw = subprocess.check_output(["git", "show", "origin/main:state.json"], timeout=20)
        json.loads(raw)
    except Exception as exc:
        log("state refresh skipped", type(exc).__name__)
        return False
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(raw)
        os.replace(tmp, path)
    except OSError:
        log("state refresh skipped", "write failed")
        return False
    return True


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
    """Cancel wedged scans. A fresh scan stays. Dispatch only when stale."""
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
            log(f"leaving scan run {run_id} alone (fresh last_run)")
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


def _as_unix(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 10_000_000_000:
            ts /= 1000.0
        return ts
    dt = parse_last_run(value) if isinstance(value, str) else None
    if dt is None:
        return None
    return dt.timestamp()


def last_call_unix(state):
    """Newest coin-call time from alerted or call_log. None if nothing was posted."""
    newest = None
    for bucket_name in ("alerted", "call_log"):
        bucket = (state or {}).get(bucket_name)
        if not isinstance(bucket, dict):
            continue
        for rec in bucket.values():
            if not isinstance(rec, dict):
                ts = _as_unix(rec)
            else:
                ts = _as_unix(rec.get("called_at")) or _as_unix(rec.get("ts"))
            if ts is None:
                continue
            if newest is None or ts > newest:
                newest = ts
    return newest


def warning_api_name(text):
    """Map a scan_health warning onto the API that failed. Gaps are not APIs."""
    raw = str(text or "").strip()
    low = raw.lower()
    if not raw or low.startswith("scan gap"):
        return ""
    if "x search failed" in low or low.startswith("x ") or "narrative x search failed" in low:
        return "x"
    if "rugcheck" in low:
        return "rugcheck"
    if " failed" in low:
        name = raw.split(" failed", 1)[0].strip().lower().replace(" ", "_")
        return name
    return ""


def sustained_api_failures(health, now=None):
    """APIs whose scan_health warnings rose on every recent pass for a sustained time."""
    health = health if isinstance(health, dict) else {}
    history = [row for row in (health.get("history") or []) if isinstance(row, dict)]
    if len(history) < API_FAIL_PASSES:
        return []
    window = history[-API_FAIL_PASSES:]
    names = []
    seen = set()
    for row in window:
        for warning in row.get("warnings") or []:
            name = warning_api_name(warning)
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    failing = []
    for name in names:
        hits = []
        for row in window:
            warnings = row.get("warnings") or []
            if any(warning_api_name(item) == name for item in warnings):
                hits.append(row)
        if len(hits) < API_FAIL_PASSES:
            continue
        start = _as_unix(hits[0].get("ts"))
        end = _as_unix(hits[-1].get("ts"))
        if start is None or end is None:
            continue
        if (end - start) < API_FAIL_SECONDS and len(history) >= API_FAIL_PASSES:
            # Seven 5-minute passes span about 30 minutes; allow a couple of minutes of jitter.
            if (end - start) < (API_FAIL_SECONDS - 120):
                continue
        failing.append(name)
    return failing


def completed_scan_runs(runs):
    """Completed scan.yml runs, newest first, ignoring cancelled waiters."""
    out = []
    for run in runs or []:
        if scan_run_id(run) is None:
            continue
        if str(run.get("status") or "") != "completed":
            continue
        conclusion = str(run.get("conclusion") or "")
        if conclusion in SKIP_CONCLUSIONS:
            continue
        out.append(run)
    out.sort(key=lambda run: str(run.get("updated_at") or run.get("created_at") or ""), reverse=True)
    return out


def recent_scan_runs_failed(runs, needed=FAILED_RUNS_NEEDED):
    done = completed_scan_runs(runs)
    if len(done) < needed:
        return False
    recent = done[:needed]
    return all(str(run.get("conclusion") or "") in FAILED_CONCLUSIONS for run in recent)


def list_completed_scan_runs(repo):
    payload, err = gh(
        "GET",
        f"/repos/{repo}/actions/workflows/scan.yml/runs?status=completed&per_page=15",
    )
    if err or not isinstance(payload, dict):
        log("could not list completed scan runs", err or "bad payload")
        return []
    return [run for run in (payload.get("workflow_runs") or []) if scan_run_id(run)]


def health_findings(state, now, runs=None):
    """Return plain-language problems for the four health cases. Empty means healthy."""
    state = state if isinstance(state, dict) else {}
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    findings = []
    last = state.get("last_run")
    if needs_restart(last, now, HEALTH_STALE_SECONDS):
        findings.append(
            f"(a) state.json last_run is stale: {last!r} is more than about 30 minutes old"
        )
    if recent_scan_runs_failed(runs or []):
        findings.append("(b) the most recent completed scan runs failed")
    apis = sustained_api_failures(state.get("scan_health"), now=now)
    if apis:
        findings.append(
            "(c) the same API kept failing in scan_health for a sustained time: "
            + ", ".join(apis)
        )
    called = last_call_unix(state)
    if called is None or (now.timestamp() - called) > NO_CALL_SECONDS:
        if called is None:
            findings.append("(d) no Telegram coin call is recorded in state.json")
        else:
            age_h = (now.timestamp() - called) / 3600.0
            findings.append(
                f"(d) no Telegram coin call for {age_h:.1f} hours (limit 48)"
            )
    return findings


def issue_body(findings, last_run):
    lines = [
        "The free scanner watchdog found a health problem.",
        "",
        "This issue is automatic. It updates in place and closes when every check recovers.",
        "Health alerts stay on GitHub. Telegram channels only get coin calls.",
        "",
        f"last_run: {last_run or 'missing'}",
        "",
        "Open checks:",
    ]
    for item in findings:
        lines.append(f"- {item}")
    lines.extend([
        "",
        "Checks:",
        "- (a) last_run older than about 30 minutes",
        "- (b) the most recent completed scan runs failed",
        "- (c) the same API failing in scan_health on every recent pass for a sustained time",
        "- (d) no Telegram coin call for 48 hours",
    ])
    return "\n".join(lines) + "\n"


def ensure_health_label(repo):
    payload, err = gh("GET", f"/repos/{repo}/labels/{HEALTH_LABEL}")
    if not err and isinstance(payload, dict):
        return True
    _created, create_err = gh("POST", f"/repos/{repo}/labels", {
        "name": HEALTH_LABEL,
        "color": "b60205",
        "description": "Automatic scanner health issue from the free watchdog",
    })
    if create_err and create_err != "HTTP 422":
        log("could not create scanner-health label", create_err)
        return False
    return True


def list_health_issues(repo, state="open"):
    payload, err = gh(
        "GET",
        f"/repos/{repo}/issues?labels={HEALTH_LABEL}&state={state}&per_page=20",
    )
    if err or not isinstance(payload, list):
        log("could not list scanner-health issues", err or "bad payload")
        return []
    issues = []
    for item in payload:
        if not isinstance(item, dict) or item.get("pull_request"):
            continue
        issues.append(item)
    return issues


def sync_health_issue(findings, last_run):
    """Open, update, or close the single scanner-health issue. Never uses Telegram."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo or "/" not in repo:
        log("GITHUB_REPOSITORY missing, skip health issue")
        return False
    if not ensure_health_label(repo):
        return False
    open_issues = list_health_issues(repo, "open")
    if findings:
        body = issue_body(findings, last_run)
        if open_issues:
            issue = open_issues[0]
            number = issue.get("number")
            if (issue.get("body") or "") == body and (issue.get("title") or "") == HEALTH_TITLE:
                log(f"scanner-health issue #{number} already current")
                return True
            _updated, err = gh("PATCH", f"/repos/{repo}/issues/{number}", {
                "title": HEALTH_TITLE,
                "body": body,
                "labels": [HEALTH_LABEL],
            })
            if err:
                log("could not update scanner-health issue", err)
                return False
            log(f"updated scanner-health issue #{number}")
            for extra in open_issues[1:]:
                extra_no = extra.get("number")
                gh("PATCH", f"/repos/{repo}/issues/{extra_no}", {"state": "closed"})
            return True
        closed = list_health_issues(repo, "closed")
        if closed:
            number = closed[0].get("number")
            _updated, err = gh("PATCH", f"/repos/{repo}/issues/{number}", {
                "title": HEALTH_TITLE,
                "body": body,
                "state": "open",
                "labels": [HEALTH_LABEL],
            })
            if err:
                log("could not reopen scanner-health issue", err)
                return False
            log(f"reopened scanner-health issue #{number}")
            return True
        created, err = gh("POST", f"/repos/{repo}/issues", {
            "title": HEALTH_TITLE,
            "body": body,
            "labels": [HEALTH_LABEL],
        })
        if err or not isinstance(created, dict):
            log("could not open scanner-health issue", err or "bad payload")
            return False
        log(f"opened scanner-health issue #{created.get('number')}")
        return True
    if not open_issues:
        return True
    for issue in open_issues:
        number = issue.get("number")
        gh("POST", f"/repos/{repo}/issues/{number}/comments", {
            "body": "Recovered: last_run is fresh enough, recent scan runs are not failing, API failures are not sustained, and a coin call landed within 48 hours.",
        })
        _closed, err = gh("PATCH", f"/repos/{repo}/issues/{number}", {"state": "closed"})
        if err:
            log(f"could not close scanner-health issue #{number}", err)
            return False
        log(f"closed scanner-health issue #{number}")
    return True


def maybe_repair(last_run, now):
    """Existing cheap self-repair. Fresh loops stay up. Stale loops get cancelled and redispatched."""
    if not needs_restart(last_run, now):
        if (os.environ.get("GITHUB_SHA") or "").strip():
            restart_scan(last_run, now)
        age_dt = parse_last_run(last_run)
        age = (now - age_dt).total_seconds() if age_dt else -1
        log(f"fresh last_run={last_run} age={age:.0f}s")
        return True
    if recently_dispatched():
        log(f"stale last_run={last_run!r}, restart already requested")
        return True
    log(f"stale last_run={last_run!r}, restarting the scan loop")
    dispatched = restart_scan(last_run, now)
    if dispatched:
        mark_dispatched()
    return dispatched


def main():
    refreshed = refresh_local_state()
    now = datetime.now(timezone.utc)
    state = load_state()
    last = state.get("last_run")
    if not refreshed:
        # Do not cancel a live loop from a checkout that may be hours old.
        log("state refresh failed, leaving the scan loop alone")
        return 0
    repaired = maybe_repair(last, now)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    runs = list_completed_scan_runs(repo) if repo else []
    findings = health_findings(state, now, runs=runs)
    if findings:
        log("health findings:", "; ".join(findings))
        # Repair first when a health case is open and the cheap restart has not already run.
        if needs_restart(last, now) and not repaired:
            repaired = maybe_repair(last, now)
        sync_health_issue(findings, last)
    else:
        log("health checks clear")
        sync_health_issue([], last)
    if needs_restart(last, now) and not repaired:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Elon / Trump post watcher. Free sources, no AI, GitHub Actions.

Each run checks about once a minute for 4.5 minutes, then exits.
The first successful read of a source only records ids. Later posts can
alert. A source that fails every attempt in the run exits non-zero.

  python watcher/watch.py --dry-run
"""
import copy
import json
import os
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import alert
import dex
import keywords
import net
import safety
import sources

STATE_PATH = os.path.join(HERE, "state.json")
SCANNER_STATE = os.path.join(ROOT, "state.json")
RUN_SECONDS = 4.5 * 60
INTERVAL = 60
COIN_WINDOW = 60 * 60
REJECT_FOR = 30 * 60
T0 = time.time()


def log(*parts):
    print(f"[{time.time() - T0:6.1f}s]", *parts, flush=True)


def empty_state():
    return {
        "seen": {"elon": [], "trump": []},
        "seeded": {"elon": False, "trump": False},
        "watches": [],
        "crypto_posted": [],
        "alerted_cas": [],
        "rejected": {},
        "search_cursor": 0,
        "last_run": "",
    }


def load_state(path):
    if not os.path.exists(path):
        return empty_state()
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"watcher state unreadable: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("watcher state unreadable")
    base = empty_state()
    base.update(data)
    for source in ("elon", "trump"):
        if not isinstance(base["seen"].get(source), list):
            base["seen"][source] = []
        base["seeded"][source] = bool(base["seeded"].get(source))
    if not isinstance(base.get("watches"), list):
        base["watches"] = []
    if not isinstance(base.get("crypto_posted"), list):
        base["crypto_posted"] = []
    if not isinstance(base.get("alerted_cas"), list):
        base["alerted_cas"] = []
    if not isinstance(base.get("rejected"), dict):
        base["rejected"] = {}
    return base


def save_state(data, path=STATE_PATH):
    data["last_run"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tmp = path + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(data, handle, indent=1, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


class Store:
    def __init__(self, data, persist):
        self.data = data
        self.persist = persist

    def save(self):
        if self.persist:
            save_state(self.data)


def scanner_cas():
    """Mints the main scanner already posted. Read-only, so the two jobs do not clobber state.json."""
    try:
        with open(SCANNER_STATE) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        log("scanner state.json not read; using the watcher list only")
        return set()
    cas = set()
    if isinstance(data, dict):
        for key in ("alerted", "call_log"):
            block = data.get(key)
            if isinstance(block, dict):
                cas.update(str(item) for item in block)
    return cas


def alerted_set(data):
    cas = set(str(item) for item in data.get("alerted_cas") or [])
    cas |= scanner_cas()
    return cas


def _remember_seen(data, source, post_id):
    seen = data["seen"].setdefault(source, [])
    if post_id not in seen:
        seen.append(post_id)
    if len(seen) > 200:
        del seen[:-200]


def _card_image(metrics):
    """Reuse the scanner card when that module imports. A broken import still posts text."""
    try:
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        import scanner
        fd, path = tempfile.mkstemp(suffix=".png", prefix="watcher-")
        os.close(fd)
        scanner.compose_alert_image(
            {"name": metrics.get("name"), "sym": metrics.get("sym"), "image": metrics.get("image")},
            path,
        )
        return path
    except Exception as exc:
        log("card image skipped:", type(exc).__name__)
        return None


def send_crypto(store, watch, live):
    if watch.get("crypto_sent") or watch["id"] in store.data["crypto_posted"]:
        watch["crypto_sent"] = True
        return
    watch["crypto_sent"] = True
    store.data["crypto_posted"].append(watch["id"])
    store.data["crypto_posted"] = store.data["crypto_posted"][-200:]
    store.save()
    text = alert.build_crypto(watch, limit=1000 if watch.get("image") else 4000)
    ok = alert.deliver(text, live, image_url=watch.get("image") or "")
    if not ok:
        watch["crypto_sent"] = False
        store.data["crypto_posted"] = [i for i in store.data["crypto_posted"] if i != watch["id"]]
        store.save()
        log(f"crypto send failed {watch['id']}; will retry")
        return
    log(f"crypto alert {watch['source']} {watch['id']} ({watch.get('crypto_term')})")
    store.save()


def send_coin(store, watch, metrics, info, keyword, live):
    ca = metrics.get("ca")
    if not ca or watch.get("coin_sent"):
        return False
    if ca in alerted_set(store.data):
        log(f"skip {ca[:8]}: already alerted")
        return False
    watch["coin_sent"] = True
    watch["coin_ca"] = ca
    watch["matched"] = keyword
    store.data["alerted_cas"].append(ca)
    store.save()
    text = alert.build_coin(watch, metrics, info, keyword)
    keyboard = alert.coin_keyboard(ca, metrics.get("url"), watch.get("url"))
    image_path = _card_image(metrics)
    try:
        ok = alert.deliver(
            text,
            live,
            image_url="" if image_path else (metrics.get("image") or ""),
            image_path=image_path or "",
            keyboard=keyboard,
        )
    finally:
        if image_path:
            try:
                os.remove(image_path)
            except OSError:
                pass
    if not ok:
        watch["coin_sent"] = False
        watch["coin_ca"] = ""
        store.data["alerted_cas"] = [item for item in store.data["alerted_cas"] if item != ca]
        store.save()
        log(f"coin send failed {ca[:8]}; will retry")
        return False
    log(f"coin alert {watch['id']} {metrics.get('sym')} {ca}")
    store.save()
    return True


def adopt(store, post, live):
    if post.get("image_only"):
        log(f"image-only {post['source']} {post['id']} ({post['kind']}); no OCR, not watching")
        return
    hit = keywords.crypto_hit(post.get("scan_text"))
    found = keywords.extract_keywords(post.get("scan_text"))
    if not hit and not found:
        log(f"no keywords {post['source']} {post['id']}; not watching")
        return
    posted_at = post.get("posted_at")
    if not isinstance(posted_at, (int, float)):
        log(f"no timestamp {post['id']}; crypto only, no coin watch")
        found = []
        posted_at = time.time()
    window_open = time.time() < posted_at + COIN_WINDOW
    if not window_open:
        found = []
        if not hit:
            log(f"{post['source']} {post['id']} older than 60 min; not watching for a coin")
            return
    watch = {
        "id": post["id"],
        "source": post["source"],
        "who": post["who"],
        "text": (post.get("text") or "")[:4000],
        "url": post.get("url") or "",
        "image": post.get("image") or "",
        "posted_at": posted_at,
        "keywords": found,
        "crypto": bool(hit),
        "crypto_term": hit,
        "crypto_sent": False,
        "coin_sent": False,
        "coin_ca": "",
        "matched": "",
    }
    store.data["watches"].append(watch)
    log(
        f"new {post['source']} {post['id']} {post['kind']}"
        f" crypto={hit or '-'} keywords={found}"
    )
    if watch["crypto"]:
        send_crypto(store, watch, live)


def ingest(store, source, posts, live):
    data = store.data
    if not data["seeded"].get(source):
        ids = [p["id"] for p in posts if not p.get("removed")]
        data["seen"][source] = ids[-200:]
        data["seeded"][source] = True
        store.save()
        log(f"{source}: seeded {len(ids)} posts, no alerts")
        return
    seen = set(data["seen"].get(source) or [])
    known = {w.get("id") for w in data["watches"]}
    fresh = 0
    for post in posts:
        if post.get("removed"):
            _remember_seen(data, source, post["id"])
            log(f"{source}: removed {post['id']} skipped")
            continue
        if post["id"] in seen or post["id"] in known:
            continue
        _remember_seen(data, source, post["id"])
        fresh += 1
        adopt(store, post, live)
    store.save()
    log(f"{source}: {fresh} new")


def prune(data, now):
    kept = []
    for watch in data["watches"]:
        expired = now >= (watch.get("posted_at") or 0) + COIN_WINDOW
        crypto_done = (not watch.get("crypto")) or watch.get("crypto_sent")
        coin_done = watch.get("coin_sent") or not watch.get("keywords") or expired
        if crypto_done and coin_done:
            continue
        kept.append(watch)
    data["watches"] = kept[-50:]
    rejected = {}
    for ca, ts in (data.get("rejected") or {}).items():
        if isinstance(ts, (int, float)) and now - ts < 2 * COIN_WINDOW:
            rejected[ca] = ts
    data["rejected"] = rejected


def _hard_reject(reason):
    text = (reason or "").lower()
    return "missing" not in text and "unavailable" not in text


def refresh(store, live, caps):
    now = time.time()
    prune(store.data, now)
    for watch in store.data["watches"]:
        if watch.get("crypto") and not watch.get("crypto_sent"):
            send_crypto(store, watch, live)
    open_watches = [
        w for w in store.data["watches"]
        if not w.get("coin_sent") and w.get("keywords") and now < (w.get("posted_at") or 0) + COIN_WINDOW
    ]
    open_watches.sort(key=lambda w: w.get("posted_at") or 0)
    if not open_watches:
        log("no open coin watches")
        return
    profiles, perr = dex.latest_profile_pairs()
    if perr:
        log("token profiles:", perr)
    else:
        log(f"token profiles: {len(profiles)} solana pairs")
    keywords_now = []
    seen_kw = set()
    for watch in open_watches:
        for kw in watch["keywords"]:
            if kw.lower() not in seen_kw:
                seen_kw.add(kw.lower())
                keywords_now.append(kw)
    if not keywords_now:
        return
    cursor = int(store.data.get("search_cursor") or 0) % len(keywords_now)
    take = min(caps["searches"], len(keywords_now))
    picked = [keywords_now[(cursor + i) % len(keywords_now)] for i in range(take)]
    store.data["search_cursor"] = cursor + take
    log(f"searching {take}/{len(keywords_now)} keywords")
    alerted = alerted_set(store.data)
    safety_left = caps["safety"]
    checked = set()
    for kw in picked:
        pairs, err = dex.search_pairs(kw)
        time.sleep(0.25)
        if pairs is None:
            log(f"dex search {kw!r} failed: {err}")
            pairs = []
        extra = [p for p in profiles if dex.matches_keyword(p, kw)]
        merged = dex.dedupe_pairs(list(pairs) + extra)
        gated = 0
        for watch in open_watches:
            if watch.get("coin_sent"):
                continue
            if kw.lower() not in {item.lower() for item in watch["keywords"]}:
                continue
            for pair in merged:
                why = dex.gate_reason(pair, kw, watch.get("posted_at"))
                if why:
                    continue
                gated += 1
                ca = dex.mint_of(pair)
                if ca in alerted or ca in checked:
                    continue
                rejected_at = store.data["rejected"].get(ca)
                if isinstance(rejected_at, (int, float)) and now - rejected_at < REJECT_FOR:
                    continue
                if safety_left <= 0:
                    log("safety cap reached; remaining pairs wait until the next pass")
                    store.save()
                    return
                safety_left -= 1
                checked.add(ca)
                report, rerr = safety.fetch_report(ca)
                if not report:
                    log(f"BLOCKED {ca[:8]}: RugCheck unavailable ({rerr})")
                    continue
                accounts, supply_ui, host = safety.largest_accounts(ca, log=log)
                ok, reason, info = safety.evaluate(report, accounts, supply_ui)
                if host:
                    log(f"largest accounts {ca[:6]} via {host}")
                if not ok:
                    log(f"BLOCKED {ca[:8]}: {reason}")
                    if _hard_reject(reason):
                        store.data["rejected"][ca] = now
                    continue
                metrics = dex.pair_metrics(pair)
                if send_coin(store, watch, metrics, info, kw, live):
                    alerted.add(ca)
                    break
        log(f"dex {kw!r}: {len(merged)} pairs, {gated} inside the post window")
    store.save()


def iteration(store, source_ok, cli_dry, live, caps):
    work = store
    if cli_dry:
        work = Store(copy.deepcopy(store.data), persist=False)
        for source in ("elon", "trump"):
            if not work.data["seeded"].get(source):
                log(f"{source}: a real first run seeds current ids and does not alert")
                log(f"{source}: dry-run previews those posts as if they were new")
                work.data["seeded"][source] = True
                work.data["seen"][source] = []
    for source, fetch in (("elon", sources.fetch_elon), ("trump", sources.fetch_trump)):
        posts, err = fetch()
        if err:
            log(f"{source}: source error {err} (retry next pass, not a crash)")
            continue
        source_ok[source] = True
        log(f"{source}: fetched {len(posts)}")
        ingest(work, source, posts, live)
    refresh(work, live, caps)
    log(
        f"pass watches={len(work.data['watches'])}"
        f" alerted_cas={len(work.data['alerted_cas'])}"
    )


def run(cli_dry, live):
    try:
        data = load_state(STATE_PATH)
    except RuntimeError as exc:
        log("heartbeat: FAIL", exc)
        return 1
    store = Store(data, persist=not cli_dry)
    source_ok = {"elon": False, "trump": False}
    caps = {"searches": 8 if cli_dry else 12, "safety": 2 if cli_dry else 4}
    deadline = time.time() + RUN_SECONDS
    n = 0
    try:
        while True:
            n += 1
            started = time.time()
            log(f"heartbeat: iteration {n} start")
            iteration(store, source_ok, cli_dry, live, caps)
            if not cli_dry:
                store.save()
            if cli_dry:
                break
            remain = deadline - time.time()
            if remain < 20:
                break
            nap = min(remain - 5, max(0.0, INTERVAL - (time.time() - started)))
            if nap > 1:
                log(f"heartbeat: sleeping {nap:.0f}s")
                time.sleep(nap)
    except Exception:
        log("heartbeat: FAIL unexpected")
        log(net.redact(traceback.format_exc())[-2000:])
        if not cli_dry:
            try:
                store.save()
            except Exception:
                log("state save failed")
        return 1
    failed = [name for name, ok in source_ok.items() if not ok]
    if failed:
        log("heartbeat: FAIL sources never succeeded:", ",".join(failed))
        return 1
    log(f"heartbeat: ok iterations={n}")
    return 0


def main(argv):
    cli_dry = "--dry-run" in argv
    env_dry = os.environ.get("DRY_RUN", "") == "1"
    live = not (cli_dry or env_dry)
    log(f"heartbeat: start dry_run={not live} chat={alert.chat_id()}")
    if live and not os.environ.get("TELEGRAM_BOT_TOKEN", ""):
        log("TELEGRAM_BOT_TOKEN is not set. Use --dry-run to test without it.")
        log("heartbeat: FAIL")
        return 1
    return run(cli_dry, live)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

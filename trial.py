"""Free 24-hour VIP trials.

The bot only removes people it recorded from a trial invite link (name starts
with "trial-"). Paid joins and everyone else are never banned.

Invite links use member_limit=1 and expire_date. They do not use
creates_join_request (Telegram rejects that pair).
"""
import time
from datetime import datetime, timezone

import requests

import links
import templates

SESSION = requests.Session()
GETUPDATES_TIMEOUT = 0  # short poll. A positive value is Telegram's long poll and can stall a scan.
TRIAL_BUDGET_SECONDS = 25
_API_DEADLINE = None
TRIAL_SECONDS = 24 * 3600
TRIAL_DAILY_CAP = 50
# Known free channel id, used only to read the bot's admin rights.
FREE_CHAT_NUMERIC = "-1005624075350"
JOINED = {"member", "administrator", "restricted"}
LEFT = {"left", "kicked"}


def log(*parts):
    print("[trial]", *parts, flush=True)


def redact(text, token):
    return text.replace(token, "***") if token and text else text


def bucket(state):
    trial = state.setdefault("trial", {})
    if not isinstance(trial.get("issued"), dict):
        trial["issued"] = {}
    if not isinstance(trial.get("members"), dict):
        trial["members"] = {}
    daily = trial.get("daily")
    if not isinstance(daily, dict):
        trial["daily"] = {"day": "", "count": 0}
    return trial


def _day(now):
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def _daily(state, now):
    daily = bucket(state)["daily"]
    day = _day(now)
    if daily.get("day") != day:
        daily["day"] = day
        daily["count"] = 0
    return daily


def link_name(user_id):
    return f"trial-{user_id}"


def is_trial_name(name):
    return isinstance(name, str) and name.startswith("trial-")


def start_arg(text):
    """Payload after /start, or '' when the command has none. None if not /start."""
    if not isinstance(text, str):
        return None
    parts = text.strip().split()
    if not parts:
        return None
    cmd = parts[0].split("@", 1)[0]
    if cmd != "/start":
        return None
    if len(parts) == 1:
        return ""
    return parts[1]


def invite_payload(chat_id, name, now):
    """createChatInviteLink body. member_limit and creates_join_request cannot mix."""
    return {
        "chat_id": chat_id,
        "name": name[:32],
        "expire_date": int(now) + TRIAL_SECONDS,
        "member_limit": 1,
    }


def decide_issue(state, user_id, now):
    """One trial per Telegram user, ever, and at most TRIAL_DAILY_CAP new links per UTC day."""
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        return {"action": "skip", "why": "no user"}
    issued = bucket(state)["issued"]
    if str(user_id) in issued:
        return {"action": "already", "user_id": user_id}
    if _daily(state, now).get("count", 0) >= TRIAL_DAILY_CAP:
        return {"action": "capped", "user_id": user_id}
    return {"action": "issue", "user_id": user_id, "name": link_name(user_id)}


def record_issued(state, user_id, name, now, url=""):
    issued = bucket(state)["issued"]
    issued[str(user_id)] = {"ts": int(now), "name": name, "url": url}
    daily = _daily(state, now)
    daily["count"] = int(daily.get("count") or 0) + 1


def record_join(state, user_id, name, url, joined_at, invite_link_name):
    """Record a trial join. Does not move a paid member back to trial or reset the clock."""
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        return
    members = bucket(state)["members"]
    key = str(user_id)
    current = members.get(key)
    if isinstance(current, dict) and current.get("status") in ("paid", "removed", "admin"):
        return
    if isinstance(current, dict) and current.get("status") == "trial" and current.get("joined_at"):
        current["link_name"] = name or current.get("link_name")
        if url:
            current["invite_link"] = url
        return
    members[key] = {
        "status": "trial",
        "joined_at": int(joined_at),
        "link_name": name,
        "invite_link": url,
        "invite_name": invite_link_name,
    }


def mark_paid(state, user_id, now):
    members = bucket(state)["members"]
    rec = members.get(str(user_id))
    if not isinstance(rec, dict):
        return False
    if rec.get("status") == "paid":
        return True
    rec["status"] = "paid"
    rec["paid_at"] = int(now)
    return True


def removal_due(rec, now):
    if not isinstance(rec, dict) or rec.get("status") != "trial":
        return False
    joined = rec.get("joined_at")
    if isinstance(joined, bool) or not isinstance(joined, (int, float)):
        return False
    return joined + TRIAL_SECONDS <= now


def users_to_remove(state, now):
    due = []
    for key, rec in bucket(state)["members"].items():
        if removal_due(rec, now):
            due.append(key)
    return due


def can_remove(member):
    """False for creator/administrator. True for a normal member or someone already gone."""
    if not isinstance(member, dict):
        return False
    status = member.get("status")
    if status in ("creator", "administrator"):
        return False
    return status in ("member", "restricted", "left", "kicked")


def _same_chat(a, b):
    return str(a) == str(b)


def apply_chat_member(state, upd, vip_chat, now):
    """Record trial joins in the VIP channel. A later non-trial rejoin is marked paid.

    Joins that are not trial links, from people we do not already track, are ignored.
    """
    if not isinstance(upd, dict) or not vip_chat:
        return "ignore"
    chat = upd.get("chat") or {}
    if not _same_chat(chat.get("id"), vip_chat):
        return "ignore"
    new = upd.get("new_chat_member") or {}
    old = upd.get("old_chat_member") or {}
    user = (new.get("user") or {}).get("id")
    if isinstance(user, bool) or not isinstance(user, int):
        return "ignore"
    if new.get("status") not in JOINED or old.get("status") not in LEFT:
        return "ignore"
    invite = upd.get("invite_link") or {}
    name = invite.get("name") if isinstance(invite, dict) else ""
    url = invite.get("invite_link") if isinstance(invite, dict) else ""
    if is_trial_name(name):
        record_join(state, user, name, url or "", upd.get("date") or now, name)
        return "trial"
    if str(user) in bucket(state)["members"]:
        mark_paid(state, user, now)
        return "paid"
    return "ignore"


def apply_message(state, message, now):
    if not isinstance(message, dict):
        return {"action": "skip", "why": "not a message"}
    chat = message.get("chat") or {}
    if chat.get("type") != "private":
        return {"action": "skip", "why": "not private"}
    if start_arg(message.get("text")) != "trial":
        return {"action": "skip", "why": "not trial"}
    user = (message.get("from") or {}).get("id")
    return decide_issue(state, user, now)


def remember_offset(state, updates):
    last = 0
    for upd in updates or []:
        uid = upd.get("update_id") if isinstance(upd, dict) else None
        if isinstance(uid, int) and uid > last:
            last = uid
    if last:
        bucket(state)["update_offset"] = last + 1
    return bucket(state).get("update_offset")


def _past_deadline():
    return _API_DEADLINE is not None and time.time() > _API_DEADLINE


def _api(token, method, payload):
    """One Telegram call. getUpdates stays a short poll. Other calls retry HTTP 429 only."""
    if _past_deadline():
        return False, {}, "time budget"
    body = dict(payload or {})
    tries = 3
    if method == "getUpdates":
        body["timeout"] = GETUPDATES_TIMEOUT
        tries = 1
    url = f"https://api.telegram.org/bot{token}/{method}"
    err = "no response"
    for attempt in range(tries):
        if _past_deadline():
            return False, {}, "time budget"
        try:
            r = SESSION.post(url, json=body, timeout=15)
        except requests.RequestException as exc:
            # No retry: a lost response may already have created an invite or removed a member.
            return False, {}, type(exc).__name__
        try:
            parsed = r.json()
        except ValueError:
            parsed = {}
        if r.status_code == 429 and attempt < tries - 1 and not _past_deadline():
            wait = 3
            try:
                wait = min(max(int((parsed.get("parameters") or {}).get("retry_after", 3)), 1), 10)
            except (TypeError, ValueError):
                wait = 3
            err = "HTTP 429"
            time.sleep(wait)
            continue
        if r.status_code == 200 and parsed.get("ok"):
            return True, parsed.get("result"), ""
        desc = redact(str(parsed.get("description") or r.text[:160]), token)
        return False, parsed.get("result"), f"HTTP {r.status_code} {desc}"
    return False, {}, err


def describe_rights(label, member):
    if not isinstance(member, dict):
        return f"trial rights FAIL {label}: no member record. Riley must make the bot an admin."
    status = member.get("status")
    if status == "creator":
        return f"trial rights {label}: creator"
    if status != "administrator":
        return (
            f"trial rights FAIL {label}: status {status}. "
            "Riley must make the bot an admin with invite-users and ban rights."
        )
    invite = bool(member.get("can_invite_users"))
    ban = bool(member.get("can_restrict_members"))
    pin = bool(member.get("can_pin_messages"))
    post = bool(member.get("can_post_messages"))
    if invite and ban:
        extra = []
        if label.startswith("free"):
            extra.append(f"can_post_messages={'yes' if post else 'no'}")
            extra.append(f"can_pin_messages={'yes' if pin else 'no'}")
        suffix = (" " + " ".join(extra)) if extra else ""
        return (
            f"trial rights {label}: administrator can_invite_users=yes "
            f"can_restrict_members=yes{suffix}"
        )
    missing = []
    if not invite:
        missing.append("invite-users (can_invite_users)")
    if not ban:
        missing.append("ban (can_restrict_members)")
    return (
        f"trial rights FAIL {label}: missing {', '.join(missing)}. "
        "Riley must grant those admin rights."
    )


def check_rights(token, vip_chat):
    """Read-only. Returns {label: (ok_invite, ok_ban, line)}."""
    report = {}
    if not token:
        log("trial rights FAIL getMe: no bot token in this environment")
        return report
    ok, me, err = _api(token, "getMe", {})
    if not ok or not isinstance(me, dict):
        log(f"trial rights FAIL getMe: {err or 'no result'}")
        return report
    bot_id = me.get("id")
    username = me.get("username") or ""
    log(f"getMe: id={bot_id} username=@{username}")
    if username and username != links.TRIAL_BOT_USERNAME:
        log(f"trial: bot username @{username} does not match @{links.TRIAL_BOT_USERNAME}")
    chats = []
    if vip_chat:
        chats.append(("vip", vip_chat))
    chats.append(("free", links.FREE_CHAT_ID))
    chats.append(("free-id", FREE_CHAT_NUMERIC))
    for label, chat_id in chats:
        ok, member, err = _api(token, "getChatMember", {"chat_id": chat_id, "user_id": bot_id})
        if not ok or not isinstance(member, dict):
            line = f"trial rights FAIL {label}: getChatMember {err or 'failed'}"
            log(line)
            report[label] = (False, False, line)
            continue
        line = describe_rights(label, member)
        log(line)
        status = member.get("status")
        if status == "creator":
            report[label] = (True, True, line)
        elif status == "administrator":
            report[label] = (
                bool(member.get("can_invite_users")),
                bool(member.get("can_restrict_members")),
                line,
            )
        else:
            report[label] = (False, False, line)
    return report


def _dm(token, user_id, text, dry_run, api=None):
    if dry_run:
        log(f"dry-run would DM {user_id}")
        return True
    caller = api if api is not None else (lambda method, payload: _api(token, method, payload))
    ok, _result, err = caller("sendMessage", {
        "chat_id": user_id,
        "text": text,
        "disable_web_page_preview": True,
    })
    if not ok:
        log(f"DM to {user_id} failed: {err}")
    return ok


def issue_from_decision(state, token, vip_chat, decision, now, dry_run):
    action = decision.get("action")
    user_id = decision.get("user_id")
    if action == "already":
        _dm(token, user_id, templates.TRIAL_ALREADY.format(url=links.VIP_JOIN_URL), dry_run)
        return
    if action == "capped":
        log(f"trial cap {TRIAL_DAILY_CAP}/day reached")
        _dm(token, user_id, templates.TRIAL_FULL.format(url=links.VIP_JOIN_URL), dry_run)
        return
    if action != "issue":
        return
    name = decision["name"]
    if dry_run:
        log(f"dry-run would create invite {name} for {user_id}")
        return
    ok, result, err = _api(token, "createChatInviteLink", invite_payload(vip_chat, name, now))
    if not ok or not isinstance(result, dict) or not result.get("invite_link"):
        log(f"createChatInviteLink failed for {user_id}: {err}")
        return
    url = result["invite_link"]
    record_issued(state, user_id, name, now, url)
    sent = _dm(token, user_id, templates.TRIAL_DM.format(url=url), False)
    if not sent:
        log(f"trial link created for {user_id} but the DM failed")


def apply_updates(state, updates, token, vip_chat, now, dry_run, allow_invite):
    for upd in updates or []:
        if not isinstance(upd, dict):
            continue
        try:
            if isinstance(upd.get("message"), dict):
                decision = apply_message(state, upd["message"], now)
                if decision.get("action") in ("issue", "already", "capped"):
                    if decision.get("action") == "issue" and not allow_invite:
                        log("trial rights FAIL: not creating a link (bot cannot invite users)")
                    else:
                        issue_from_decision(state, token, vip_chat, decision, now, dry_run)
            if isinstance(upd.get("chat_member"), dict):
                kind = apply_chat_member(state, upd["chat_member"], vip_chat, now)
                if kind == "trial":
                    user = ((upd["chat_member"].get("new_chat_member") or {}).get("user") or {}).get("id")
                    log(f"recorded trial join user {user}")
                elif kind == "paid":
                    user = ((upd["chat_member"].get("new_chat_member") or {}).get("user") or {}).get("id")
                    log(f"marked paid user {user}; will not remove them")
        except Exception as exc:
            log(f"update {upd.get('update_id')} failed: {type(exc).__name__}")
    if not dry_run:
        remember_offset(state, updates)


def expire_members(state, token, vip_chat, now, dry_run, allow_ban, bot_id=None, api=None):
    """Ban then unban expired trial members so they can rejoin through the paid link."""
    if api is None:
        api = lambda method, payload: _api(token, method, payload)
    if not vip_chat:
        log("trial: TELEGRAM_CHAT_ID unset; not removing anyone")
        return
    for key in users_to_remove(state, now):
        rec = bucket(state)["members"][key]
        try:
            user_id = int(key)
        except (TypeError, ValueError):
            continue
        if bot_id and user_id == bot_id:
            continue
        if dry_run or not allow_ban:
            why = "dry-run" if dry_run else "missing ban right"
            log(f"{why}: would remove trial user {user_id} after 24h (not kicking)")
            continue
        ok, member, err = api("getChatMember", {"chat_id": vip_chat, "user_id": user_id})
        if not ok or not isinstance(member, dict):
            log(f"skip remove {user_id}: getChatMember failed ({err})")
            continue
        if not can_remove(member):
            rec["status"] = "admin"
            rec["kept_reason"] = member.get("status")
            log(f"skip remove {user_id}: status {member.get('status')}")
            continue
        banned, _result, ban_err = api("banChatMember", {"chat_id": vip_chat, "user_id": user_id})
        if not banned:
            log(f"banChatMember failed for {user_id}: {ban_err}")
            continue
        unbanned, _result, unban_err = api("unbanChatMember", {
            "chat_id": vip_chat,
            "user_id": user_id,
            "only_if_banned": True,
        })
        if not unbanned:
            rec["status"] = "banned"
            log(f"unbanChatMember failed for {user_id}: {unban_err}; will retry unban")
            continue
        rec["status"] = "removed"
        rec["removed_at"] = int(now)
        if _dm(token, user_id, templates.TRIAL_OVER.format(url=links.VIP_JOIN_URL), False, api=api):
            rec["dm_sent"] = True
        log(f"removed trial user {user_id}")
    if dry_run or not allow_ban:
        return
    for key, rec in list(bucket(state)["members"].items()):
        if not isinstance(rec, dict) or rec.get("status") != "banned":
            continue
        try:
            user_id = int(key)
        except (TypeError, ValueError):
            continue
        unbanned, _result, unban_err = api("unbanChatMember", {
            "chat_id": vip_chat,
            "user_id": user_id,
            "only_if_banned": True,
        })
        if not unbanned:
            log(f"unban retry failed for {user_id}: {unban_err}")
            continue
        rec["status"] = "removed"
        rec["removed_at"] = int(now)
        if not rec.get("dm_sent"):
            if _dm(token, user_id, templates.TRIAL_OVER.format(url=links.VIP_JOIN_URL), False, api=api):
                rec["dm_sent"] = True


def drain_updates(token, offset):
    """Pull pending updates. Each call passes the next offset, which confirms the previous batch."""
    collected = []
    cursor = offset
    for _ in range(5):
        payload = {
            "timeout": 0,
            "limit": 100,
            "allowed_updates": ["message", "chat_member"],
        }
        if cursor:
            payload["offset"] = cursor
        ok, result, err = _api(token, "getUpdates", payload)
        if not ok:
            log(f"getUpdates failed: {err}")
            # A later page already confirmed earlier updates. Process those; keep the old offset if we got nothing.
            return collected, bool(collected)
        if not isinstance(result, list) or not result:
            break
        collected.extend(upd for upd in result if isinstance(upd, dict))
        last = max(upd.get("update_id", 0) for upd in result if isinstance(upd, dict))
        cursor = last + 1 if last else cursor
        if len(result) < 100:
            break
    return collected, True


def peek_updates(token, offset):
    """One getUpdates. Does not call again, so Telegram keeps the updates queued."""
    payload = {
        "timeout": 0,
        "limit": 100,
        "allowed_updates": ["message", "chat_member"],
    }
    if offset:
        payload["offset"] = offset
    ok, result, err = _api(token, "getUpdates", payload)
    if not ok:
        log(f"getUpdates failed: {err}")
        return []
    return result if isinstance(result, list) else []


def announce_once(state, token, dry_run):
    trial = bucket(state)
    if trial.get("announced"):
        if trial.get("pin_ok") or dry_run:
            return
        message_id = trial.get("announce_message_id")
        if not message_id:
            return
        ok, _result, err = _api(token, "pinChatMessage", {
            "chat_id": links.FREE_CHAT_ID,
            "message_id": message_id,
            "disable_notification": True,
        })
        if ok:
            trial["pin_ok"] = True
            log("pinned the trial button in the free channel")
        else:
            log(f"could not pin the trial button ({err}). Riley should pin it in @MemeCoinLoungeFree.")
        return
    if dry_run:
        log("dry-run would post the Free 24h VIP trial button in the free channel")
        return
    ok, result, err = _api(token, "sendMessage", {
        "chat_id": links.FREE_CHAT_ID,
        "text": templates.TRIAL_ANNOUNCE,
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [[
            {"text": templates.BTN_TRIAL, "url": links.TRIAL_START_URL},
        ]]},
    })
    if not ok or not isinstance(result, dict):
        log(f"could not post the trial button ({err})")
        return
    trial["announced"] = True
    trial["announce_message_id"] = result.get("message_id")
    pin_ok, _result, pin_err = _api(token, "pinChatMessage", {
        "chat_id": links.FREE_CHAT_ID,
        "message_id": result.get("message_id"),
        "disable_notification": True,
    })
    trial["pin_ok"] = bool(pin_ok)
    if pin_ok:
        log("posted and pinned the trial button in the free channel")
    else:
        log(f"posted the trial button but could not pin it ({pin_err}). Riley should pin that message.")


def _save(state, dry_run):
    if dry_run:
        return
    import scanner
    scanner.save_state(state)


def run(state, token, dry_run, vip_chat, now=None):
    """One pass: read updates, issue links, drop expired trials. Dry-run never bans."""
    global _API_DEADLINE
    _API_DEADLINE = time.time() + TRIAL_BUDGET_SECONDS
    now = time.time() if now is None else now
    bucket(state)
    if not token:
        log("no bot token; skipping (nobody is removed)")
        return
    ok, me, err = _api(token, "getMe", {})
    if not ok or not isinstance(me, dict):
        log(f"getMe failed ({err}); skipping (nobody is removed)")
        return
    bot_id = me.get("id")
    rights = check_rights(token, vip_chat)
    vip_rights = rights.get("vip", (False, False, ""))
    allow_invite = bool(vip_rights[0])
    allow_ban = bool(vip_rights[1])
    if not allow_invite:
        log("trial rights FAIL: bot cannot create VIP invite links until Riley grants invite-users")
    if not allow_ban:
        log("trial rights FAIL: bot will not remove trial members until Riley grants ban rights")
    offset = bucket(state).get("update_offset")
    if dry_run:
        pending = peek_updates(token, offset)
        log(f"dry-run: {len(pending)} pending updates, not consuming them and not kicking anyone")
        # Decisions only. Do not record issued links or advance the offset.
        shadow = {"trial": {
            "issued": dict(bucket(state)["issued"]),
            "members": {k: dict(v) for k, v in bucket(state)["members"].items() if isinstance(v, dict)},
            "daily": dict(bucket(state)["daily"]),
        }}
        for upd in pending:
            if isinstance(upd, dict) and isinstance(upd.get("message"), dict):
                decision = apply_message(shadow, upd["message"], now)
                if decision.get("action") == "issue":
                    log(f"dry-run would DM a trial link to {decision.get('user_id')}")
        for key in users_to_remove(state, now):
            log(f"dry-run would remove trial user {key} after 24h (not kicking)")
        log("dry-run would post the trial button only if it is not already announced")
        return
    updates, updates_ok = drain_updates(token, offset)
    if updates_ok:
        apply_updates(state, updates, token, vip_chat, now, False, allow_invite)
    expire_members(state, token, vip_chat, now, False, allow_ban, bot_id=bot_id)
    announce_once(state, token, False)
    _save(state, False)

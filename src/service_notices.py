"""Short server-authored notices for conversational clients, never memory records."""
import json
import sqlite3
import time

import automation_policy
import sync_policy

DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS service_notice_receipts(
 client TEXT NOT NULL, kind TEXT NOT NULL, edition TEXT NOT NULL, sent INTEGER NOT NULL,
 PRIMARY KEY(client,kind));
CREATE TRIGGER IF NOT EXISTS service_notice_revoke AFTER DELETE ON clients BEGIN
 DELETE FROM service_notice_receipts WHERE client=OLD.id;
END;
"""
# An optional reviewed release announcement (edition, expiration, plain text).
# Never source this from a request, model output or user-authored memory.
ANNOUNCEMENT = None


def _candidates(db, actor, now):
    uid, who = actor["id"], (actor["project"], actor["user"])
    row = db.execute("""SELECT expires FROM clients WHERE id=? AND project=? AND user=?
        AND private=1 AND access IN ('read','write') AND (expires=0 OR expires>?)""",
                     (uid, *who, now)).fetchone()
    if not row:
        return
    expires = row[0]
    if expires and expires <= now + 7 * DAY:
        yield "expiry", str(expires), "当前连接授权将在 7 天内到期，请在 EternityX Memory 核对。"
    if automation_policy.paired(db, who, uid) and automation_policy.mode(db, who) != "paused":
        latest = sync_policy.VERSION
        report = db.execute("SELECT version FROM sync_versions WHERE client=? AND project=? AND owner=?",
                            (uid, *who)).fetchone()
        if not report:
            yield "unreported", latest, (
                f"此连接未上报 Memory Sync 版本，可能使用旧插件。最新版为 {latest}。"
                "请先核对本机版本，升级需要本人确认。")
        else:
            state = sync_policy.status("", report[0])["state"]
            if state in ("blocked", "required", "available"):
                level = {"blocked": "安全更新，相关同步已暂停", "required": "低于兼容下限",
                         "available": "可升级"}[state]
                yield "update", latest + state, (
                    f"Memory Sync 上次上报 {report[0]}，最新版 {latest}，{level}。升级需要本人确认。")
        activity = db.execute("SELECT counts,received FROM automation_activity WHERE client=?", (uid,)).fetchone()
        if activity and 0 <= now - activity[1] <= 3600:
            pending = json.loads(activity[0]).get("pending")
            if type(pending) is int and pending >= 10:
                yield "pending", str(now // DAY), "此连接最近上报至少 10 项待同步，请检查连接和队列状态。"
    if ANNOUNCEMENT and now < ANNOUNCEMENT[1]:
        yield "service", ANNOUNCEMENT[0], ANNOUNCEMENT[2]


def deliver(store, actor, result):
    """One notice per response. A race, a lock or missing metadata leaves the reply intact."""
    if not actor.get("private") or actor.get("access") not in ("read", "write"):
        return result
    try:
        with store.db() as db:
            db.execute("PRAGMA busy_timeout=15")
            now = int(time.time())
            uid = actor["id"]
            sent = dict(db.execute("SELECT kind,edition FROM service_notice_receipts WHERE client=?", (uid,)))
            for kind, edition, text in _candidates(db, actor, now):
                if sent.get(kind) == edition:
                    continue
                db.execute("BEGIN IMMEDIATE")
                # Recheck current grants, version and pending state under the write lock.
                if (kind, edition, text) not in _candidates(db, actor, now):
                    break
                changed = db.execute("""INSERT INTO service_notice_receipts VALUES(?,?,?,?)
                    ON CONFLICT(client,kind) DO UPDATE SET edition=excluded.edition,sent=excluded.sent
                    WHERE edition<>excluded.edition AND sent<=excluded.sent-?""",
                                     (uid, kind, edition, now, DAY if kind == "pending" else 0))
                if changed.rowcount:
                    return dict(result, service_notice=dict(code=kind, text="【EternityX 服务通知】" + text))
    except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OSError, PermissionError):
        pass
    return result


def http(store, actor, request, result, *, search=False):
    # Old strict context validators require exactly text + items. Background
    # capabilities checks should never consume a notice intended for the user.
    mode = request.headers.getlist("x-eternityx-notices")
    if "sync_update" in result or (not mode and not search) or (mode and mode not in (["1"], ["text"])):
        return result
    reply = deliver(store, actor, result)
    if mode == ["text"] and "text" in result and "service_notice" in reply:
        body = result["text"]
        reply["text"] = reply["service_notice"]["text"] + ("\n\n" + body if body else "")
    return reply

"""Authenticated, advisory Sync telemetry. No reported value grants access."""
import sqlite3
import time
from fastapi import HTTPException
from adapters.eternityx.sync_version import VERSION, HEADER, order

MINIMUM = "1.0.0-beta.2"
# Only explicitly withdrawn releases lose sync access. Unknown legacy
# installations still go through the independent delivery/queue policy.
WITHDRAWN = frozenset()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_versions(
    client TEXT PRIMARY KEY, project TEXT NOT NULL, owner TEXT NOT NULL,
    channel TEXT NOT NULL, version TEXT NOT NULL, reported INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS forget_sync_version AFTER DELETE ON clients BEGIN
    DELETE FROM sync_versions WHERE client=OLD.id;
END;
"""


def status(channel, current):
    value = order(current)
    state = ("blocked" if current in WITHDRAWN else "required" if value < order(MINIMUM)
             else "available" if value < order(VERSION) else "current" if current == VERSION else "ahead")
    return dict(channel=channel, current=current, latest=VERSION, minimum=MINIMUM, state=state)


def report(store, actor, request, tasks):
    headers = request.headers.getlist(HEADER)
    if len(headers) != 1 or not actor.get("private") or actor.get("access") not in ("read", "write"):
        return
    channel, _, version = headers[0].partition("/")
    if channel not in ("codex", "hermes"):
        return
    try:
        info = status(channel, version)
    except ValueError:
        return
    path = request.scope["route"].path
    if path not in ("/v1/context", "/v1/capabilities"):
        if info["state"] == "blocked" and path in ("/v1/memories", "/v1/learning"):
            raise HTTPException(503, "Sync 安全更新，暂停提交并保留本地队列")
        return
    request.state.sync_update = info
    args = actor["id"], actor["project"], actor["user"]
    _record(store, args, channel, version, time.time(), tasks)


def _record(store, args, channel, version, now, tasks=None):
    # A startup writer can hold SQLite longer than the interactive time budget.
    # Retry once after the HTTP response, never replay the user's request.
    try:
        with store.db() as db:
            db.execute("PRAGMA busy_timeout=35" if tasks is not None else "PRAGMA busy_timeout=1500")
            previous = db.execute("""SELECT channel,version,reported FROM sync_versions
                WHERE client=? AND project=? AND owner=?""", args).fetchone()
            if previous and (previous[2] >= now or (
                    tuple(previous)[:2] == (channel, version) and previous[2] > now - 86400)):
                return
            db.execute("""INSERT OR REPLACE INTO sync_versions
                SELECT id,project,user,?,?,? FROM clients
                WHERE id=? AND project=? AND user=? AND private=1
                AND NOT EXISTS(SELECT 1 FROM sync_versions WHERE client=? AND reported>=?)""",
                       (channel, version, now, *args, args[0], now))
    except sqlite3.OperationalError as exc:
        if tasks is not None and getattr(exc, "sqlite_errorcode", 0) & 255 in (5, 6):
            tasks.add_task(_record, store, args, channel, version, now)


def attach(db, who, clients):
    if not clients or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_versions'").fetchone():
        return
    rows = {uid: (channel, version, when) for uid, channel, version, when in db.execute(
        "SELECT client,channel,version,reported FROM sync_versions WHERE project=? AND owner=?", who)}
    for c in clients:
        item = rows.get(c["id"])
        if item:
            channel, version, when = item
            c["sync"] = dict(status(channel, version), reported=when)
        else:
            c["sync"] = dict(state="unknown", latest=VERSION)


def response(request, result):
    info = getattr(request.state, "sync_update", None)
    return dict(result, sync_update=info) if info else result

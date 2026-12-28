"""EternityX Memory Sync for the public Hermes Python SDK. No credentials at import time."""
from collections import OrderedDict
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
from threading import Lock
import time

from hermes_sdk import CliArgument, CliResult, HookContext, Plugin, ToolCall, turn
from hermes_sdk.hooks import AddContext, TurnInput, TurnReply

from . import checkout, learning, turn_consent
from .client import _validated_text, automatic_query, deep_candidate
from .diagnostics import History
from .connection import Grant, SECRET, owner, pair, recall_header, request

plugin = Plugin()
plugin.cli_command("eternityx pair", "Pair this profile with EternityX Memory.",
                   arguments=(CliArgument("--workspace", help="Absolute project directory"),))(pair)
plugin.cli_command("etxm pair", "Pair this profile with EternityX Memory.",
                   arguments=(CliArgument("--workspace", help="Absolute project directory"),))(pair)


@plugin.cli_command("etxm status", "Check this profile's EternityX connection.")
@plugin.cli_command("eternityx status", "Check this profile's EternityX connection.")
def status(ctx, args):
    try:
        grant = Grant.load(ctx.services)
        if grant is None:
            return CliResult("Not paired. Run hermes eternityx pair.", 1)
        grant.verify(ctx.services)
        mode = "off" if not grant.proof else ("allowed" if policy(ctx.services, grant) else "paused by server")
        return CliResult(f"Connected to {grant.project} as {grant.member}. Automatic learning: {mode}.")
    except Exception:
        return CliResult("Cannot verify the connection. Check the profile, directory and EternityX Memory permissions.", 1)


@plugin.cli_command("etxm disconnect", "Remove the local EternityX grant from this profile.")
@plugin.cli_command("eternityx disconnect", "Remove the local EternityX grant from this profile.")
def disconnect(ctx, args):
    if ctx.ui is None or ctx.services.process_role != "cli" or not ctx.ui.confirm("Disconnect this profile?"):
        return CliResult("No changes made.", 1)
    try:
        ctx.services.secrets.delete(SECRET)
    except Exception:
        return CliResult("Could not remove the grant. Revoke the device in EternityX Memory.", 1)
    return CliResult("Restart Hermes and revoke the device in EternityX Memory to end access on all running sessions.")


# One-use permissions, no text or credentials. The key includes the exact grant,
# workspace, session, turn and user input so a different actor cannot inherit it.
_pending = OrderedDict()
_lock = Lock()
_LOCAL = {"cli", "tui", "desktop", "terminal", "local"}
_BACKGROUND = ("HERMES_KANBAN_TASK", "HERMES_KANBAN_RUN_ID", "HERMES_DELEGATED_CHILD_CONTEXT",
               "_HERMES_CRON_EXTERNAL_WORKER", "_HERMES_CRON_WORKER_BOOT", "HERMES_CRON_SESSION",
               "HERMES_SINGLE_QUERY_SESSION")


def current(ctx, event=None):
    session, services = ctx.session, ctx.services
    sid = session.session_id
    if (services.process_role not in {"cli", "tui"} or session.surface not in _LOCAL
            or session.cron or session.origin or session.key or not sid
            or re.match(r"^(?:bg_|btw_|preview_)", sid, re.I)
            or any(os.getenv(flag) not in (None, "", "0") for flag in _BACKGROUND)):
        return None
    if event is None:
        if ctx.session_id != sid:
            return None
    elif (event.platform not in _LOCAL or event.session_id != sid or not event.turn_id
          or getattr(event, "parent_session_id", None) or getattr(event, "sender_id", None)
          or not isinstance(event.user_message, str)):
        return None
    grant = Grant.load(services)
    if grant is None or not session.cwd or not Path(session.cwd).is_absolute():
        return None
    cwd = Path(session.cwd).resolve(strict=True)
    if not cwd.is_dir() or not cwd.is_relative_to(grant.root):
        return None
    if event is not None:
        grant.path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    return grant, str(cwd)


def tag(grant, cwd, event):
    raw = json.dumps([event.session_id, event.turn_id, event.platform, cwd, event.user_message])
    return hmac.digest(grant.scope.encode(), raw.encode(), "sha256").hex()


def policy(services, grant):
    if not grant.proof:
        return None
    reply = request(services, grant.server, "learning/status", grant.token, proof=grant.proof, timeout=2)
    if (reply.get("channel") != "hermes" or reply.get("policy") not in ("explicit", "balanced", "review")
            or reply.get("paused") is not False
            or not all(reply.get(k) is True for k in ("bound", "enabled", "verified"))):
        return None
    return reply


# A new hook closes tool access immediately, even for an ineligible turn.
# Cache only digests and counters, never SDK contexts, grants or workspace paths.
_sessions = OrderedDict()


class _Session:
    def __init__(self):
        self.scope = None
        self.history = History()
        self.ready = False


def _scope(bound, surface):
    grant, cwd = bound
    return hmac.digest(grant.scope.encode(), json.dumps([cwd, surface]).encode(), "sha256")


def _key(ctx):
    return owner(ctx.services), hashlib.sha256(ctx.session.session_id.encode()).digest()


def _diagnostics(ctx, feedback=None):
    try:
        key = _key(ctx)
        with _lock:
            session = _sessions.get(key)
            if not session or not session.ready:
                return {"error": "unavailable"}
        bound = current(ctx)
        if (bound and session.scope == _scope(bound, ctx.session.surface)
                and turn_consent.allowed(bound[0], "hermes", ctx.session_id)):
            with _lock:
                if _sessions.get(key) is session:
                    return session.history.report() if feedback is None else session.history.feedback(*feedback)
    except Exception:
        pass
    return {"error": "unavailable"}


@plugin.tool
def eternityx_diagnose(ctx: ToolCall) -> dict:
    """Show local session recall counters and opaque events. Prepared does not prove model use."""
    return _diagnostics(ctx)


@plugin.tool
def eternityx_feedback(ctx: ToolCall, event: str, reason: str) -> dict:
    """On explicit request, label a diagnosed event locally: irrelevant, wrong_project, stale, conflict, sensitive, missed or useful."""
    return _diagnostics(ctx, (event, reason))


@plugin.on(turn.before_start)
def recall(ctx: HookContext, event: TurnInput) -> AddContext | None:
    update = None
    try:
        started = time.time()
        clock = time.monotonic()
        key = _key(ctx)
        session = _Session()
        with _lock:
            previous = _sessions.pop(key, None)
            _sessions[key] = session
            while len(_sessions) > 256:
                _sessions.popitem(last=False)
        bound = current(ctx, event)
        if not bound:
            return
        grant, cwd = bound
        query = event.user_message
        session.scope = _scope(bound, ctx.session.surface)
        with _lock:
            if _sessions.get(key) is not session:
                return
            if previous and previous.scope == session.scope:
                session.history = previous.history
        if not turn_consent.allowed(grant, "hermes", event.session_id, query) or not learning.permitted_turn(query):
            return
        branch = checkout.local(grant, cwd)
        if grant.proof and learning.eligible_turn(query):
            with _lock:
                if _sessions.get(key) is not session:
                    return
                _pending[tag(grant, cwd, event)] = (started, branch)
                while len(_pending) > 256:
                    _pending.popitem(last=False)
        state, returned, prepared, text = "skipped", None, 0, ""
        if automatic_query(query) and not any(
                (learning.analyze(**part) or {}).get("op") in ("remember", "correct", "forget")
                for part in learning.extract(query)):
            data = dict(query=query.strip(), limit=4)
            if branch and grant.proof and learning.branch_compatible(query, branch):
                data["branch"] = branch
            elif branch:
                branch = None
            try:
                signed = None
                direct = deep_candidate(data["query"])
                if branch is not None and (direct or data["query"].endswith(("?", "？"))):
                    signed = recall_header(grant, event.session_id, event.turn_id, data)
                timeout = 3 if signed and direct else 1.8
                reply = request(ctx.services, grant.server, "context", grant.token, data,
                                timeout=timeout, signed=signed)
                update = reply.pop("sync_update", None)
                items = reply.get("items")
                returned = len(items) if isinstance(items, list) else None
                state = "empty" if reply == {"items": [], "text": ""} else "filtered"
                text = _validated_text(reply, automatic=True, release=branch is not None, preferences_only=branch is None)
                if text and branch and any(not learning.branch_compatible(row[k], branch)
                                           for row in items for k in ("title", "content")):
                    text = ""
                if text:
                    prepared = len(items) if branch is not None else sum(row["kind"] == "preference" for row in items)
                    state = "prepared"
            except Exception as exc:
                state = "timeout" if isinstance(exc, TimeoutError) else "error"
                text, prepared = "", 0
        if (current(ctx, event) != bound or session.scope != _scope(bound, ctx.session.surface)
                or (branch is not None and checkout.local(grant, cwd) != branch)
                or not turn_consent.allowed(grant, "hermes", event.session_id)):
            return
        with _lock:
            if _sessions.get(key) is not session:
                return
            session.history.record(state, (time.monotonic() - clock) * 1000, returned, prepared, len(text))
            session.ready = True
            from .sync_version import announce
            notice = announce(grant.path, update, "hermes") if state not in ("error", "timeout") else ""
            text = "\n".join(filter(None, (notice, text)))
            return AddContext(text) if text else None
    except Exception:
        return None  # A missing identity, SDK service or server must never break the user's chat.


@plugin.on(turn.reply_ready)
def remember(ctx: HookContext, event: TurnReply) -> None:
    try:
        bound = current(ctx, event)
        if not bound:
            return
        grant, cwd = bound
        uid = tag(grant, cwd, event)
        with _lock:
            ticket = _pending.pop(uid, None)
        if not ticket or not grant.proof or not turn_consent.allowed(grant, "hermes", event.session_id):
            return
        started, branch = ticket
        if not 0 <= time.time() - started <= 3600 or checkout.local(grant, cwd) != branch:
            return
        items = learning.extract(event.user_message, event.assistant_response)
        if not items:
            return
        permission = policy(ctx.services, grant)
        if not permission:
            return
        if permission["policy"] == "explicit":
            items = [part for part in items if part["origin"] == "user"
                     and (learning.analyze(**part) or {}).get("op") == "remember"]
        body = dict(channel="hermes", event_id=uid, occurred_at=int(started))
        if "epoch" in permission:
            age = permission.get("elapsed_ms")
            if (type(age) is not int or age < 0 or started <= time.time() - age / 1000
                    or not re.fullmatch("[a-f0-9]{32}", permission["epoch"])):
                return
            body["epoch"] = permission["epoch"]
        if branch != "":
            items = [part for part in items if not learning.branch_stage(**part) or
                     (branch and permission.get("branch") is True
                      and learning.branch_compatible(part["snippet"], branch))]
            if any(learning.branch_stage(**part) for part in items):
                body["branch"] = branch
        if items and current(ctx, event) == bound and turn_consent.allowed(grant, "hermes", event.session_id):
            request(ctx.services, grant.server, "learning", grant.token, dict(body, items=items), proof=grant.proof)
    except Exception:
        return  # No fallback write or credential-bearing worker.

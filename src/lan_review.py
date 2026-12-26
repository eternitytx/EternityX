"""Bound, owner-delegated routine votes. Never infer a grant from a model name.

Only the existing private review worker may call this module. The flash and
Astra steps share one job, so admission counts both calls and token budgets.
"""
from dataclasses import dataclass, replace
from datetime import datetime

import agent_ledger
import agent_policy
import automation_policy as policy
import lan_control
from assist import Assistant
from model_gateway import Connection


@dataclass(frozen=True, repr=False)
class Route:
    model: Connection
    astra: Assistant | None
    grant: tuple
    issued: float
    direct: Assistant | None = None

    def can_resume(self, db, who, prior):
        # A mixed-source or edit-only hold has no valid routine vote. A
        # complex-only pin must not wake these jobs or repeatedly bill LAN.
        return bool(self.direct or (self.astra and db.execute(
            """SELECT 1 FROM agent_ledger WHERE project=? AND owner=? AND job=?
               AND provider='flash' AND status='ok' AND model=?""",
            (*who, prior["job"], self.model.model)).fetchone()))

    def covers(self, record):
        # Only new review targets are enrolled. Older approved material may
        # still be checked separately as evidence under its own source ACL.
        try:
            created = datetime.fromisoformat(record["created"])
            return (created.utcoffset() is not None and
                    int(created.timestamp() * 1000) >= int(self.issued * 1000))
        except (KeyError, IndexError, ValueError, OverflowError, TypeError):
            return False


def enabled(queue, who):
    return lan_control.enabled(queue, who, "review")


def authority(db, queue, who):
    """Pin the existing delegation and schedule, independent of cloud connectivity."""
    if (not enabled(queue, who) or policy.hold.suspended(db, who)
            or policy.hold.daily_paused(db, who)
            or not policy.allows(db, who, "global_cloud", provider="astra")):
        return None
    row = db.execute("""SELECT a.enabled_at,a.token,d.consent,g.generation,g.binding,s.version,
            h.version,m.sources FROM astra_delegation a
        JOIN draft_access d USING(project,owner,token)
        JOIN astra_daily_access g USING(project,owner,consent)
        JOIN astra_daily_schedule s USING(project,owner,binding)
        JOIN automation_modes m USING(project,owner,generation)
        LEFT JOIN automation_holds h USING(project,owner)
        WHERE a.project=? AND a.owner=? AND m.mode='managed' AND g.binding<>''
          AND g.binding=json_extract(m.providers,'$.astra')""", who).fetchone()
    return tuple(row) if row else None


def select(db, queue, who, client, astra, *, record=None):
    """A missing or rotated local binding must never select the cloud model."""
    import astra_decisions
    grant = authority(db, queue, who)
    if not grant or not astra_decisions._allowed(db, who, client):
        return None
    selection = lan_control.grant(db, queue, who, "review", client=client)
    if not selection:
        return None
    model, nonce, issued = selection
    if not isinstance(model, Connection) or model.who != who or not nonce or not issued:
        return None
    route = Route(model, astra, (*grant, client, nonce, agent_policy.read(db, who).model_dump_json()),
                  issued, direct=astra)
    if record is not None and not route.covers(record):
        return None
    import review_binding
    reviewer, epoch = review_binding.resolve(db, queue, who, "review", default=astra,
                                              selection=(client, selection))
    return replace(route, astra=reviewer, grant=(*route.grant, epoch))


def same_source(db, who, client, refs):
    """Only forward single-source history from the same authorized installation."""
    import memory_events
    for uid, revision in refs.values():
        original = memory_events.lookup(db, who, uid, 1)
        if (not original or original["client"] != client or original["scope"] != "private"
                or original["source"] not in ("writer", "learning")
                or db.execute("SELECT 1 FROM memory_learning_fence WHERE client=? AND max_seq>=?",
                              (client, original["seq"])).fetchone()):
            return False
        if revision != 1:
            event = memory_events.lookup(db, who, uid, revision)
            if (revision != 2 or not event or event["source"] != "system"
                    or event["action"] != "confirm" or event["batch"] != original["id"]
                    or original["status"] != "draft" or original["source"] != "writer"):
                return False
    return True


def reserved(db, who, job, provider, model):
    return bool(db.execute("""SELECT 1 FROM agent_ledger l JOIN agent_dispatch d USING(job,provider)
        WHERE l.project=? AND l.owner=? AND l.job=? AND l.provider=? AND l.model=?
          AND l.status='running' AND d.returned_model IS NULL AND d.diagnostic IS NULL""",
        (*who, job, provider, model.model)).fetchone())


def dispatch(queue, who, job, route, message, current, escalate):
    """Escalate only a validated substantive vote. Do not forward the LAN reply."""
    import astra_decisions

    provider, model = "flash", route.model
    trace = {}

    def check():
        with queue.store.db() as db:
            db.execute("BEGIN")
            if not reserved(db, who, job, provider, model) or not current(db):
                raise PermissionError("审核授权或候选已变化")

    response = astra_decisions._call(model, message, check=check, trace=trace, lan=True)
    if not response or not response[0] or not escalate(response[0]):
        return provider, model, response, trace

    _, usage, actual, elapsed = response
    with queue.store.db(True) as db:
        if not reserved(db, who, job, provider, model):
            return provider, model, None, {"hold": "interrupted"}
        agent_policy.finish(db, who, job, provider, "ok", usage, elapsed, actual, None)
        try:
            valid = current(db)
        except (ValueError, KeyError, PermissionError):
            valid = False
        if not valid:
            return provider, model, None, {"hold": "revoked"}
        # The claim and current() independently verify the exact reviewer and
        # its grant epoch. Never upgrade after a transport error.
        if not route.astra:
            return provider, model, None, {"hold": "escalation"}
        provider, model = "astra", route.astra
        try:
            agent_policy.admit(db, who, job, provider, model.model, message, destination=model)
        except agent_ledger.BudgetExceeded:
            return provider, model, None, {"hold": "budget"}

    trace = {}
    response = astra_decisions._call(model, message, check=check, trace=trace)
    return provider, model, response, trace

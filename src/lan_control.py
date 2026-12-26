"""Purpose-specific, revocable LAN grants. No network access on the permission path.

A one-off Studio selection alone grants nothing to unattended consumers. An
operator can pin an additional purpose to already paired, approved sources.
The encrypted registry is scoped to the current local owner AND project.
"""
import argparse
import json
import sqlite3
import time
from types import SimpleNamespace

import agent_models as models
import ask_lan
import automation_policy as policy
import model_gateway as gateway
from memory import digest, new_id
from vault import Vault

PURPOSES = ("recall", "review")


def _source(db, who, purpose, uid):
    if (purpose not in PURPOSES or not uid or policy.mode(db, who) != "managed"
            or policy.hold.suspended(db, who)):
        return None
    mode = policy.record(db, who)
    pair = policy.paired(db, who, uid)
    if not pair or json.loads(mode["sources"]).get(uid) != pair:
        return None
    row = db.execute("""SELECT c.created, c.expires, c.client, g.channel,
          EXISTS(SELECT 1 FROM network_grants n WHERE n.client_id=c.id)
        FROM clients c JOIN learn_clients g ON g.client=c.id AND g.owner=c.user AND g.project=c.project
        JOIN members m ON m.project=c.project AND m.user=c.user
        WHERE c.project=? AND c.user=? AND c.id=?
        AND NOT EXISTS(SELECT 1 FROM memory_revoked r WHERE r.client=c.id)""", (*who, uid)).fetchone()
    if not row:
        return None
    # The source and consent rows are additional restrictions. An old cloud
    # credential is never used or reactivated by this local authorization.
    if purpose == "recall":
        proof = db.execute("""SELECT nonce,granted,binding FROM automation_lookup_grants
                    WHERE project=? AND owner=? AND client=?""", (*who, uid)).fetchone()
    else:
        if (policy.hold.daily_paused(db, who)
                or not policy.allows(db, who, "global_cloud", client=uid, provider="astra")):
            return None
        proof = db.execute("""SELECT d.token,d.consent,g.binding,a.enabled_at
            FROM draft_access d JOIN astra_delegation a USING(project,owner,token)
            JOIN astra_daily_access g USING(project,owner,consent)
            JOIN astra_daily_schedule s USING(project,owner,binding)
            WHERE d.project=? AND d.owner=? AND g.generation=? AND g.binding=?""",
            (*who, mode["generation"], json.loads(mode["providers"]).get("astra"))).fetchone()
    if not proof or not all(proof):
        return None
    return digest(json.dumps([who, purpose, uid, pair, mode["generation"], list(row), list(proof)]))


def enabled(queue, who, purpose):
    """A pinned but stale choice prevents implicit failover to another provider."""
    if purpose not in PURPOSES or not gateway.eligible(queue, who):
        return False
    try:
        with gateway.registry(who) as state:
            return purpose in state.get("lan_grants", {})
    except Exception:
        return True


def _verify(db, who, purpose, client, state):
    access, route = state.get("lan_grants", {}).get(purpose), state.get("local_ask")
    if not access or not route or access["slot"] != route["slot"]:
        return None
    binding = access["sources"].get(client)
    if not binding or _source(db, who, purpose, client) != binding:
        return None
    return ask_lan._connection(who, route), access["nonce"], access["issued"]


def grant(db, queue, who, purpose, client=None):
    if not client or purpose not in PURPOSES or not gateway.eligible(queue, who):
        return None
    try:
        with gateway.registry(who) as state:
            return _verify(db, who, purpose, client, state)
    except Exception:
        return None  # Invalid or unreadable registry never authorizes an alternative.


def summary(db, queue, who):
    """UI-only view. Do not mix these pairings into cloud eligibility or optimizer inputs."""
    if not gateway.eligible(queue, who):
        return None
    try:
        with gateway.registry(who) as state:
            pinned = state.get("lan_grants", {})
            if not pinned:
                return None
            clients = [r[0] for r in db.execute(
                "SELECT client FROM learn_clients WHERE project=? AND owner=? AND enabled=1", who)]
            counts = {}
            reviewer_source = None
            model, plaintext = "", False
            for purpose in PURPOSES:
                if purpose in pinned:
                    counts[purpose] = 0
                    for uid in clients:
                        match = _verify(db, who, purpose, uid, state)
                        if match:
                            counts[purpose] += 1
                            if purpose == "review":
                                reviewer_source = uid
                            model, plaintext = match[0].model, match[0].url.startswith("http://")
        import astra_decisions
        import lan_review
        route = reviewer_source and lan_review.select(
            db, queue, who, reviewer_source, astra_decisions._model(db, who, queue))
        return dict(**counts, model=model, plaintext=plaintext, escalation=bool(route and route.astra))
    except Exception:
        return dict(recall=0, review=0, model="", plaintext=False, escalation=False)


def selected(db, queue, who, purpose, client=None):
    result = grant(db, queue, who, purpose, client)
    return result[0] if result else None


def configure(db, queue, who, purposes, *, enable, clients=None, expected=None):
    """Terminal only. Snapshot exact active pairings; never enroll a future device."""
    if (not gateway.eligible(queue, who) or not purposes or not set(purposes) <= set(PURPOSES)
            or type(enable) is not bool):
        raise PermissionError
    changes = {}
    if enable:
        route = ask_lan.selected(queue, who)
        if not route or expected != route.model:
            raise PermissionError("请核对当前已绑定的局域网模型。")
        if clients is None:
            clients = [r[0] for r in db.execute(
                "SELECT client FROM learn_clients WHERE project=? AND owner=? AND enabled=1", who)]
        for purpose in purposes:
            sources = {uid: b for uid in clients if (b := _source(db, who, purpose, uid))}
            if not sources:
                raise PermissionError("没有已配对且持有相应用途许可的设备。")
            changes[purpose] = dict(slot=route.key_path, sources=sources, nonce=new_id(), issued=time.time())
    with gateway.registry(who, write=True) as state:
        grants = state.setdefault("lan_grants", {})
        if enable:
            if ask_lan._connection(who, state["local_ask"]) != route:
                raise PermissionError
            grants.update(changes)
        else:
            # Keep a tombstone. Revoking LAN is never a request for cloud fallback.
            for purpose in purposes:
                grants[purpose] = None
    return {p: len(changes[p]["sources"]) if enable else 0 for p in purposes}


def complete(model, message, check, *, timeout=22, schema=None):
    """Use one bound request after caller admission. No retries or model substitution."""
    if (not isinstance(model, gateway.Connection) or model.wire != "flash"
            or not str(model.key_path).startswith("lan-") or not callable(check)):
        raise models.CallError("unavailable")
    if schema is not None:
        message = dict(message, brain_schema=schema)
    if not isinstance(message.get("brain_schema"), dict):
        raise models.CallError("invalid")

    def current():
        if check() is False:
            raise PermissionError

    with models.bound_dispatch(current):
        reply = ask_lan.send(model, message, current, timeout=timeout)
    if reply.actual != model.model:
        raise models.CallError("mismatch", usage=reply.usage)
    return reply


def main():
    from local_keys import identity
    parser = argparse.ArgumentParser(description="Pin unattended LAN access to current, approved pairings only")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--enable", metavar="EXACT_MODEL_ID")
    group.add_argument("--disable", action="store_true")
    parser.add_argument("purposes", nargs="+", choices=PURPOSES)
    parser.add_argument("--allow-lan-http", action="store_true")
    args = parser.parse_args()
    root = Vault().root
    who = identity(root)[::-1]
    q = SimpleNamespace(owner=who[1], store=SimpleNamespace(root=root / "data"))
    route = ask_lan.selected(q, who)
    if args.enable and (not route or (route.url.startswith("http://") and not args.allow_lan_http)):
        parser.error("请先核对模型及明文内网传输方式。")
    db = sqlite3.connect((root / "data/eternityx.sqlite").as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        print(configure(db, q, who, args.purposes, enable=bool(args.enable), expected=args.enable))
    finally:
        db.close()


if __name__ == "__main__":
    main()

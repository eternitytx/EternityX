"""Opt-in review of a single paired web source. No grant to read history or escalate."""
import json

import agent_policy
import ask_lan
import automation_policy as policy
import lan_review
import learn_store
import model_gateway
from memory import digest


def option(db, queue, who):
    if not model_gateway.eligible(queue, who):
        return None
    try:
        authority = lan_review.authority(db, queue, who)
        if not authority or learn_store.settings(db, who)["policy"] == "review":
            return None
        with model_gateway.registry(who) as state:
            access = state.get("lan_grants", {}).get("review")
            route = state.get("local_ask")
            if not route or not access or not access.get("nonce") or access["slot"] != route["slot"]:
                return None
            model = ask_lan._connection(who, route)
            if model.who != who or model.wire != "flash":
                return None
            return model, digest(json.dumps([who, authority, access["nonce"], route["slot"],
                                             model.model, model.url]))
    except (KeyError, ValueError, OSError, PermissionError, model_gateway.Problem):
        return None


def _source(db, who, client, selection):
    if not policy.allows(db, who, "learn", client=client):
        return None
    row = db.execute("""SELECT l.generation,l.epoch,l.until,c.created,c.expires,g.updated,i.created,i.verifier
        FROM chatgpt_links l JOIN clients c ON c.id=l.client
        JOIN learn_clients g ON g.client=c.id JOIN learn_installations i ON i.client=c.id
        WHERE l.purpose='capture' AND l.client=? AND c.project=? AND c.user=?
        AND c.access='write' AND c.private=1 AND g.channel='chatgpt'
        AND NOT EXISTS (SELECT 1 FROM memory_revoked r WHERE r.client=c.id)""",(client,*who)).fetchone()
    if row:
        return digest(json.dumps([selection, client, *row]))


def authorize(db, queue, who, client, selection):
    """Only the owner may opt a particular capture into the current reviewer."""
    current = option(db, queue, who)
    binding = current and current[1] == selection and _source(db, who, client, selection)
    if not binding:
        raise PermissionError("网页授权或审核模型已变化")
    db.execute("INSERT INTO chatgpt_review_grants(client,binding) VALUES(?,?)", (client,binding))


def select(db, queue, who, row):
    if (row["channel"] != "chatgpt" or row["origin"] != "user" or row["action"] != "add"
            or row["conflict"] or row["op"] not in ("confirm", "remember")
            or (row["project"], row["owner"]) != who):
        return None
    saved = db.execute("SELECT binding FROM chatgpt_review_grants WHERE client=?", (row["client"],)).fetchone()
    if not saved:
        return None
    current = option(db, queue, who)
    if not current or saved[0] != _source(db, who, row["client"], current[1]):
        return None
    return lan_review.Route(current[0], None, (saved[0], agent_policy.read(db, who).model_dump_json()), 0)

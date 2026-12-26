"""Explicit, purpose-bound Astra escalation. Never renew a full-cloud grant.

A vault migration can retain the owner and endpoint but issue a new credential
ID. Only a local operator can authorize that new ID, separately for verified
routine reviews and for opt-in Studio agent questions.
"""
import argparse
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import agent_config
import ask_lan
import model_gateway as gateway
from memory import digest, new_id
from vault import Vault

PURPOSES = ("review", "studio")
KEY = "astra_escalation"


def _scope(db, queue, who, state, purpose):
    local = ask_lan._connection(who, state["local_ask"])
    model = queue.providers_for(who).get("astra")
    if not model or local.who != who or not gateway.eligible(queue, who):
        raise PermissionError
    if purpose == "review":
        import lan_review
        import sota_review

        consent = lan_review.authority(db, queue, who)
        if not consent or not sota_review.auto_enabled(db, who):
            raise PermissionError
        chosen, tag = sota_review.selected(db, who, queue)
        lan = state["lan_grants"]["review"]
        if tag or chosen != model or not lan or local.key_path != lan["slot"]:
            raise PermissionError
        # Includes the exact set of paired sources, grant epoch and issue time.
        consent = [consent, lan]
    elif purpose == "studio":
        row = db.execute("""SELECT binding FROM keeper_settings
            WHERE project=? AND owner=? AND cloud=1 AND binding<>''""", who).fetchone()
        if not row:
            raise PermissionError
        consent = row[0]
    else:
        raise ValueError
    slot = agent_config.verified_slot("astra", model)
    fields = ["astra-escalation/v1", who, purpose, slot, model.url, model.model,
              local.key_path, local.url, local.model, consent]
    return model, digest(json.dumps(fields, sort_keys=True))


def configure(db, queue, who, purposes, *, expected=None):
    """Terminal only. Freeze existing consents, never create pairings or edit policy."""
    import lan_control

    if not gateway.eligible(queue, who) or not purposes or not set(purposes) <= set(PURPOSES):
        raise PermissionError
    changes = {}
    with gateway.registry(who, write=True) as state:
        for purpose in purposes:
            if expected is None:
                changes[purpose] = None
                continue
            model, binding = _scope(db, queue, who, state, purpose)
            if model.model != expected:
                raise PermissionError("请核对当前 Astra 模型。")
            if purpose == "review" and not any(
                lan_control._verify(db, who, purpose, uid, state)
                for uid in state["lan_grants"]["review"]["sources"]
            ):
                raise PermissionError("没有有效的审核来源。")
            changes[purpose] = dict(binding=binding, nonce=new_id())
        state.setdefault(KEY, {}).update(changes)


def resolve(db, queue, who, purpose, *, default=None, selection=None):
    """A missing opt-in preserves the original route. Stale/disabled pins fail closed."""
    try:
        if not gateway.eligible(queue, who):
            return default, ""
        with gateway.registry(who) as state:
            pins = state.get(KEY, {})
            if purpose not in pins:
                return default, ""
            pin = pins[purpose]
            if not pin or not pin["nonce"]:
                return None, ""
            if purpose == "review":
                # Recheck the exact LAN selection even if the registry changed
                # between the source authorization and this lookup.
                import lan_control
                client, approved = selection
                if lan_control._verify(db, who, purpose, client, state) != approved:
                    return None, ""
            model, binding = _scope(db, queue, who, state, purpose)
            if binding == pin["binding"]:
                return model, pin["nonce"]
    except Exception:
        pass  # Rotation, invalid profiles, missing consent or unreadable registry.
    return None, ""


def studio(db, queue, actor):
    """Only for a current private Studio session. Not a direct cloud destination."""
    import keeper_state

    who = actor["project"], actor["user"]
    if (actor.get("access") != "studio" or not actor.get("private") or not actor.get("id")
            or actor.get("client") == "Studio Picture Review"
            or not keeper_state.active_client(db, who, actor["id"], studio_only=True)
            or (actor.get("network") and not db.execute(
                "SELECT 1 FROM network_grants WHERE client_id=?", (actor["id"],)).fetchone())):
        return None
    model, nonce = resolve(db, queue, who, "studio")
    if model and nonce:
        return "astra-" + digest(json.dumps([who, actor["id"], nonce])), model


def main():
    import local_keys

    parser = argparse.ArgumentParser(description="Bind Astra for complex cases only", allow_abbrev=False)
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--enable", metavar="EXACT_MODEL_ID")
    option.add_argument("--disable", action="store_true")
    parser.add_argument("purposes", nargs="+", choices=PURPOSES)
    args = parser.parse_args()
    root = Vault().root
    who = local_keys.identity(root)[::-1]
    providers = agent_config.load() if args.enable else {}
    queue = SimpleNamespace(owner=who[1], store=SimpleNamespace(root=root / "data"),
                            providers_for=lambda member: providers if member == who else {})
    with closing(sqlite3.connect((root / "data/eternityx.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        configure(db, queue, who, args.purposes, expected=args.enable)
    print("已绑定" if args.enable else "已停用", *args.purposes)


if __name__ == "__main__":
    main()

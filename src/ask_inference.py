"""Explicit Studio consultations. Legacy requests remain one-shot by default."""

import time

from fastapi import HTTPException
from pydantic import Field, StrictBool

import agent_ledger as ledger
import agent_models as models
import agent_policy as policy
import agent_tools as tools
import ask_candidates
import ask_judgment
import ask_lan
import ask_routes as routes
import keeper_state
import ranking
from adapters import ask_api
from adapters.eternityx import ask
from file_guard import local_scan
from memory import new_id


class Question(ask_api.ConsultQuestion):
    consent: StrictBool = Field(exclude=True)
    agent: StrictBool = Field(default=False, exclude=True)
    escalation: str = Field(default="", pattern=r"^(|astra-[a-f0-9]{64})$", exclude=True)
    target: str = Field(pattern=r"^(lan-[a-f0-9]{32}|astra-[a-f0-9]{64})$", exclude=True)


def options(db, queue, actor):
    """Return opaque configuration pins for this session. Never make a network probe."""
    who = actor["project"], actor["user"]
    result = {}
    if actor.get("client") == "Studio Picture Review":
        return result
    lan = ask_lan.selected(queue, who)
    if lan:
        result["middle"] = dict(target=lan.key_path, model=lan.model,
                                plaintext=lan.url.startswith("http://"))
    providers = queue.providers_for(who)
    if "astra" in providers and keeper_state.permitted(db, who, providers, actor["id"]):
        result["advanced"] = dict(target="astra-" + keeper_state.binding(providers),
                                  model=providers["astra"].model)
    elif lan:
        import review_binding
        pin = review_binding.studio(db, queue, actor)
        if pin:
            result["escalation"] = dict(target=pin[0], model=pin[1].model)
    return result


def _destination(db, queue, actor, target, *, escalation=False):
    ranking.require_reader(db, actor)
    if (actor["access"] != "studio" or not actor["private"] or not actor.get("id")
            or actor["client"] == "Studio Picture Review" or queue.stop.is_set()):
        raise PermissionError
    who = actor["project"], actor["user"]
    if target.startswith("lan-"):
        model = ask_lan.selected(queue, who)
        if model and model.key_path == target:
            return "flash", model
    else:
        from keeper import require_grant
        if escalation:
            import review_binding
            pin = review_binding.studio(db, queue, actor)
            if pin and pin[0] == target:
                return "astra", pin[1]
        _, providers = require_grant(db, queue, actor)
        if "astra" in providers and "astra-" + keeper_state.binding(providers) == target:
            return "astra", providers["astra"]
    raise PermissionError("模型授权或配置已变化，请刷新。")


@local_scan()
def _snapshot(db, actor, question, refs, fallback):
    """Reapply the reader, active scope, suppression, revisions and disclosure guards."""
    who = actor["project"], actor["user"]
    requested = set(refs) | {(s["id"], s["revision"]) for s in fallback["sources"]}
    allowed = routes.permissions(db, actor, question, routes.policy(db, actor))
    visible = {(r["id"], r["revision"]) for r, _ in
               routes.rows(db, allowed, (), [k for k, _ in requested], only_ids=True)}
    if requested != visible:
        raise tools.Obsolete
    notes = tools.load(db, who, refs)
    policy.ensure_allowed(db, who, notes)
    # Additional personal decision fields stay on the server. A restriction in
    # those fields also applies to the rest of the record.
    if notes and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r02_fields'").fetchone():
        notes = [n for n in notes if not any(tools.local_only(v) for (v,) in db.execute(
            """SELECT x.value FROM r02_fields f, json_tree(f.payload) x
               WHERE f.note=? AND f.revision=? AND x.type='text'""", tools.ref(n)))]
    if (len({tools.group(n["record"]) for n in notes}) > 1 or
            any(n["status"] != "active" or ask_candidates.local_only(n, n["record"]) for n in notes)
            or (notes and any(tools.local_only(value) for value in
                              (question.query, question.topic, question.branch) if value))):
        raise tools.Obsolete
    return notes


def _perform(queue, actor, question, fallback, refs, observations):
    who = actor["project"], actor["user"]
    store = queue.store
    lan = question.target.startswith("lan-")
    name = "lan" if lan else "astra"
    job = "ask-" + name + "-" + new_id()[:28]
    with store.db(True) as db:
        role, model = _destination(db, queue, actor, question.target)
        notes = _snapshot(db, actor, question, refs, fallback)
        used, message = ask_judgment.prepare(question.query, notes, include_evidence=lan)
        if not used:
            fallback["steps"].append("没有适合发送的授权原文，本次仅在本地检索。")
            return fallback
        try:
            policy.admit(db, who, job, role, model.model, message, destination=model)
        except ledger.BudgetExceeded:
            fallback["steps"].append("预算不足，本次仅在本地检索。")
            return fallback

    def current(db):
        if (_destination(db, queue, actor, question.target) != (role, model)
                or _snapshot(db, actor, question, refs, fallback) != notes):
            raise tools.Obsolete

    def check():
        with store.db() as db:
            db.execute("BEGIN")
            current(db)

    start = time.monotonic()
    status, code, usage, actual = "error", "model", {}, None
    answer = None
    try:
        # Never hold a store lock or writer across a network operation.
        with models.bound_dispatch(check):
            reply = (ask_lan.send(model, message, check) if lan
                     else models.role_complete(role, model, message))
        usage, actual = reply.usage, reply.actual
        if actual not in models.versions(model.model):
            raise models.CallError("mismatch", usage=usage)
        covered = {(n["id"], n["revision"]) for n in used}
        partial = len(used) < len(notes) or any(
            (s["id"], s["revision"]) not in covered for s in fallback["sources"])
        answer = ask_judgment.compose(reply.item, used, question.limit, partial=partial,
                                      observations=observations)
        status, code = "ok", None
    except models.CallError as exc:
        usage, actual, code = exc.usage, exc.actual, exc.code
    except (tools.Obsolete, PermissionError):
        code = "stale"
    except ValueError:
        status, code = "invalid", "invalid"
    except Exception:
        # Provider errors may contain unredacted text. Expose no vendor strings.
        code = "model"
    elapsed = int((time.monotonic() - start) * 1000)
    with store.db(True) as db:
        policy.finish(db, who, job, role, status, usage, elapsed, actual, code)
    with store.db() as db:
        db.execute("BEGIN")
        current(db)
    steps = fallback["steps"]
    steps.append(f"{name} · {code or status} · {elapsed} ms")
    if answer is None:
        steps.append("模型未返回可核验的结果，保留本地结果。")
        return fallback
    steps = ["本机初筛 · " + step for step in steps[:-1]] + steps[-1:]
    steps.append(f"{actual} 已判读 {len(used)} 条候选。已复核来源、权限和版本。")
    return ask.checked(dict(answer, steps=steps), question.model_dump())


def run(queue, actor, question):
    from keeper import local

    if not question.consent or question.depth == "fast":
        raise ValueError("请单独确认本次模型咨询，极速模式仅查本机。")
    if (question.agent and not question.target.startswith("lan-")) or (question.escalation and not question.agent):
        raise ValueError("补查仅适用于本次授权的局域网检索。")
    with queue.store.db() as db:
        _destination(db, queue, actor, question.target)
        if question.escalation:
            _destination(db, queue, actor, question.escalation, escalation=True)
    observations = {}
    fallback = local(queue.store, actor, question, observations=observations)
    if question.agent:
        import ask_agent
        try:
            return ask_agent.run(queue, actor, question, fallback, observations)
        except tools.Obsolete:
            raise HTTPException(409, "资料、版本或保护设置已变化，请重新检索。") from None
    refs = ask_candidates.candidate_refs(
        queue.store, actor, question, fallback["sources"],
        scoped_rerank=question.target.startswith("lan-"))
    try:
        return _perform(queue, actor, question, fallback, refs, observations)
    except tools.Obsolete:
        raise HTTPException(409, "资料、版本或保护设置已变化，请重新检索。") from None

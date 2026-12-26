"""Astra chooses tools. Only the host can resolve receipt-local references."""
import json

import agent_cycle
import agent_ledger
import agent_models
import agent_policy
import lan_review
import managed_evidence
import review_budget
import review_journal as journal
import review_planner
import review_tools
import review_sources


def request(message, steps, rounds):
    if len(steps) >= rounds - 1 or (steps and steps[-1]["tool"] == "decide"):
        return message
    return review_planner.build(message, steps, rounds - len(steps) - 1)


def observe(db, who, queue, note, proof, prepared, choice, *, leads=()):
    """Replay from currently authorized sources, including during the final pre-write check."""
    import draft_review
    model, message, refs, live = prepared
    data = json.loads(message["text"])
    query = data["claims"][choice["focus"]]
    result = []
    if choice["tool"] == "search_history":
        original = draft_review.current(db, who, proof)
        if not original or original["id"] != note["id"]:
            raise PermissionError
        limit = review_tools.history_limit(db, who)
        scoped = isinstance(model, lan_review.Route)
        if not leads:
            rows, mapping = review_tools.search(db, who, queue, original, proof, query, limit=limit)
            if scoped:
                allowed = {(n["id"], n["revision"]) for n, _ in
                           review_sources.peers(db, who, original, proof, bound=True)}
                rows = [r for r in rows if mapping[r["ref"]] in allowed]
                mapping = {r["ref"]: mapping[r["ref"]] for r in rows}
            capacity = limit - sum(len(c["text"]) for c in data.get("project_records", []))
            previous = set(refs.values())
            data["history"], refs = review_tools.extend(data["history"], refs, rows, mapping, limit=capacity)
            result = [key for key, value in refs.items() if value in mapping.values()
                      and (not scoped or value not in previous)]
        message = dict(message, brain_schema=json.loads(json.dumps(message["brain_schema"])))
        message["review_bindings"] = dict(message.get("review_bindings", {}))
        result.extend(review_sources.expand(db, who, queue, original, proof, query, data, message, limit,
                                            history_refs=refs.values(), peer_only=scoped, leads=leads))
        props = message["brain_schema"]["properties"]
        props["target"]["enum"] = ["none", *refs]
        for key in data["claims"]:
            props["U_" + key]["enum"] = ["U0", *(t["ref"] for t in data["user_context"])]
    elif choice["tool"] == "inspect_turn":
        result = review_tools.inspect_turn(data["user_context"], query)
    elif choice["tool"] != "decide":
        raise ValueError("无效工具")
    step = dict(choice, result=result)
    data.setdefault("investigation", []).append(step)
    message = dict(message, text=json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    return (model, message, refs, live), step


def current(db, who, queue, row, turns, prepared, steps, rounds, *, leads=()):
    import private_review
    live = getattr(queue, "refresh_draft_config", lambda: queue)()
    state = private_review.plan(db, who, live, row, turns)
    if isinstance(state, str) or state[0] != prepared[0] or agent_policy.read(db, who).rounds != rounds:
        return False
    for i, step in enumerate(steps):
        state, observed = observe(db, who, live, state[3], json.loads(row["proof"]), state,
                                  {k: step[k] for k in ("tool", "focus", "goal")},
                                  leads=leads if i == 0 else ())
        if observed != step:
            return False
    return state == prepared


def investigate(queue, who, row, turns, prepared, rounds, *, steps=(), leads=(), lan=()):
    import astra_decisions
    from private_review import hold

    job = row["job"]
    steps = list(steps)
    initial = len(steps)
    available = rounds - len(lan) + initial
    while True:
        model, message, refs, note = prepared
        if lan:
            model = model.astra
        req = request(message, steps, available)
        if req is message:
            return prepared, steps
        trace = {}

        def check():
            with queue.store.db() as db:
                db.execute("BEGIN")
                if (not lan_review.reserved(db, who, job, "astra", model)
                        or not current(db, who, queue, row, turns, prepared, steps, rounds, leads=leads)):
                    raise PermissionError

        response = astra_decisions._call(model, req, check=check, trace=trace)
        with queue.store.db(True) as db:
            if response is None:
                managed_evidence.release_unsent(db, who, job, "astra")
                hold(db, row, trace.get("hold", "revoked"))
                return None
            item, usage, actual, elapsed = response
            if not lan_review.reserved(db, who, job, "astra", model):
                hold(db, row, "interrupted")
                return None
            actual = actual if actual in agent_models.versions(model.model) else ""
            choice = review_planner.parse(item, req) if actual else None
            agent_policy.finish(db, who, job, "astra", "ok" if choice else "error", usage,
                                elapsed, actual, None if choice else trace.get("diagnostic", "invalid"))
            try:
                if not current(db, who, queue, row, turns, prepared, steps, rounds, leads=leads):
                    hold(db, row, "revoked", actual)
                    return None
                if not choice:
                    hold(db, row, trace.get("hold", "invalid" if actual else "unavailable"), actual)
                    return None

                def run(command):
                    return observe(db, who, queue, note, json.loads(row["proof"]), prepared, command)

                prepared, step = agent_cycle.step(req, item, lambda value: review_planner.parse(value, req),
                    dict.fromkeys((*review_planner.TOOLS, "decide"), run), key="tool")
                steps.append(step)
                journal.record_step(db, who, job, len(steps), step, actual,
                                    {**prepared[2], **prepared[1].get("review_bindings", {})})
                review_budget.advance(db, who, job, len(steps)-initial, model,
                                      request(prepared[1], steps, available), lan=lan)
            except agent_ledger.BudgetExceeded:
                hold(db, row, "budget", actual)
                return None
            except (PermissionError, ValueError, KeyError):
                hold(db, row, "revoked", actual)
                return None


def _new_evidence(message, labels, vote):
    """Keep supported clause handles. Only new, independently verified turns travel again."""
    data = json.loads(message["text"])
    users = [turn for turn in data["user_context"] if turn["ref"] in labels]
    # A previous verdict is usable only for the identical, fully supported
    # clause. Re-check the complete receipt before use; never transfer an
    # earlier pointer to another clause or to a new quantity/scope.
    prior = {key: ref for key, ref in vote["supported"].items() if key not in vote["gaps"]}
    data.update(user_context=users, verified_messages=len(users), history=[], prior_support=prior)
    schema = json.loads(json.dumps(message["brain_schema"]))
    props = schema["properties"]
    props["target"]["enum"] = ["none"]
    for key in data["claims"]:
        choices = ["U0", *labels]
        if key in prior:
            choices.append(prior[key])
        props["U_" + key]["enum"] = choices
    return dict(system=message["system"] +
                "\n本轮提供新增原话。prior_support 是首轮已逐项核实的分句和各自的本人原话编号。"
                "结合新旧依据判断完整提议。旧依据只对原分句有效。若新证据与该分句一致或无关，"
                "保留 ok 并引用该分句原编号，无需新原话重复证明。发现矛盾必须标出 conflict。"
                "其余分句必须由新增原话独立证明，不能借用旧编号。缺证时仍逐项标出。",
                text=json.dumps(data, ensure_ascii=False, separators=(",", ":")), brain_schema=schema)


def routine(queue, who, row, turns, prepared, rounds):
    """One LAN vote, at most one new-evidence vote, then any authorized Astra investigation."""
    import astra_decisions
    import review_clauses
    from private_review import hold

    job = row["job"]
    route, message, refs, note = prepared
    model = route.model
    steps, leads, charged = [], (), ()

    def live(db):
        return current(db, who, queue, row, turns, prepared, steps, rounds, leads=leads)

    def check():
        with queue.store.db() as db:
            db.execute("BEGIN")
            if not lan_review.reserved(db, who, job, "flash", model) or not live(db):
                raise PermissionError

    while True:
        trace = {}
        response = astra_decisions._call(model, message, check=check, trace=trace, lan=True)
        # _call has checked the narrow, per-clause schema of the current round.
        # Resolve its allowed pointers against the complete, revalidated receipt.
        vote = review_clauses.parse(response[0], refs, prepared[1]) if response else None
        if not vote:
            # Do not re-interpret an invalid follow-up under the broader original schema.
            if response and response[0]:
                response = ({}, *response[1:])
            return prepared, steps, leads, "flash", response, trace
        if not vote["gaps"] and (vote["ground"] in ("explicit", "preference")
                                 or not charged and vote["ground"] == "temporary"):
            return prepared, steps, leads, "flash", response, trace

        _, usage, actual, elapsed = response
        with queue.store.db(True) as db:
            if not lan_review.reserved(db, who, job, "flash", model):
                hold(db, row, "interrupted")
                return None
            agent_policy.finish(db, who, job, "flash", "ok", usage, elapsed, actual, None)
            charged += (model,)
            try:
                if not live(db):
                    raise PermissionError
                if len(charged) == 1 and vote["gaps"]:
                    leads = tuple((ref, *value.split(":")) for ref, value in vote["gaps"].items())
                    focus, gap, _ = next((lead for lead in leads if lead[1] == "conflict"), leads[0])
                    goal = {"time": "timeline", "conflict": "conflict", "scope": "scope",
                            "exception": "scope", "permission": "scope"}.get(gap, "support")
                    choice = dict(tool="search_history", focus=focus, goal=goal)
                    prepared, step = observe(db, who, queue, note, json.loads(row["proof"]),
                                             prepared, choice, leads=leads)
                    steps.append(step)
                    journal.record_step(db, who, job, 1, step, actual,
                                        prepared[1]["review_bindings"], leads=leads)
                    # Preserve a final independent round if a cloud reviewer is available.
                    if (step["result"] and rounds > 1 + int(bool(route.astra))
                            and vote["ground"] in ("explicit", "preference", "uncertain")
                            and all(reason in ("absent", "time", "amount", "referent", "scope")
                                    for _, reason, _ in leads)):
                        message = _new_evidence(prepared[1], step["result"], vote)
                        review_budget.advance(db, who, job, 1, model, message, provider="flash")
                        continue
                if not route.astra:
                    hold(db, row, "escalation", actual)
                    return None
                req = request(prepared[1], steps, rounds-len(charged)+len(steps))
                review_budget.advance(db, who, job, 0, route.astra, req, lan=charged)
                break
            except agent_ledger.BudgetExceeded:
                hold(db, row, "budget", actual)
                return None
            except (PermissionError, ValueError, KeyError):
                hold(db, row, "revoked", actual)
                return None

    investigation = investigate(queue, who, row, turns, prepared, rounds, steps=steps, leads=leads, lan=charged)
    if investigation:
        return *investigation, leads, "astra", None, {}

"""One bounded call chain for delegated receipt review, including LAN steps."""

import agent_ledger
import agent_models
import agent_policy


def advance(db, who, job, index, model, message, *, provider="astra", lan=()):
    """Reserve after index settled steps of this role and any prior LAN calls.

    Each role's latest receipt retains the original key. Earlier calls move
    atomically to chronological slots. Failed admission leaves every hold intact.
    """
    total = index + len(lan) if type(index) is int else 0
    if (not db.in_transaction or not 1 <= total <= 3 or index < 0
            or provider not in ("flash", "astra") or (provider == "flash" and lan)):
        raise ValueError("审核轮次或事务无效")
    limits = agent_policy.read(db, who)
    if total >= limits.rounds:
        raise agent_ledger.BudgetExceeded
    slots = [f"{job}-plan{i}" for i in range(1, 4)]
    # Both keys are unique per role. Reject foreign, duplicated, missing,
    # unaccounted or differently bound steps even when the budget is unlimited.
    expected = []
    for role, models in (("flash", lan), (provider, (model,) * index)):
        for i, previous in enumerate(models, 1):
            key = job if i == len(models) else slots[len(expected)]
            expected.append((key, role, previous.model))
    rows = list(db.execute("""SELECT l.job,l.provider,l.model,l.project,l.owner,l.status,l.total_tokens,
            d.returned_model,d.diagnostic FROM agent_ledger l LEFT JOIN agent_dispatch d
            USING(job,provider) WHERE l.job IN (?,?,?,?) ORDER BY l.seq""", (job, *slots)))
    if ([tuple(r[:3]) for r in rows] != expected
            or any(tuple(r[3:5]) != tuple(who) or r[5] != "ok" or r[8] is not None
                   or (r[7] != r[2] if r[1] == "flash" else r[7] not in agent_models.versions(r[2]))
                   for r in rows)):
        raise ValueError("审核调用与当前任务不匹配")
    if not limits.unlimited:
        size = agent_models.allowance(provider, model.model, message, model)
        if any(r[6] is None for r in rows) or size + sum(r[6] for r in rows) > limits.task_tokens:
            raise agent_ledger.BudgetExceeded
    db.execute("SAVEPOINT review_advance")
    try:
        if index:
            target = slots[total-1]
            moved = db.execute("""UPDATE agent_ledger SET job=? WHERE project=? AND owner=?
                AND job=? AND provider=? AND status='ok'""", (target, *who, job, provider))
            sent = db.execute("""UPDATE agent_dispatch SET job=? WHERE job=? AND provider=?
                AND returned_model=? AND diagnostic IS NULL""", (target, job, provider, rows[-1][7]))
            if moved.rowcount != 1 or sent.rowcount != 1:
                raise ValueError("审核回执已变化")
        agent_policy.admit(db, who, job, provider, model.model, message, destination=model)
    except BaseException:
        db.execute("ROLLBACK TO review_advance")
        raise
    finally:
        db.execute("RELEASE review_advance")

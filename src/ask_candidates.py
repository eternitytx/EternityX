"""Bounded local evidence selection for Ask. No model dispatch or persisted queries."""

from dataclasses import dataclass
from heapq import nlargest
from itertools import islice

import ask_categories as categories
import ask_routes as routes
import agent_tools as tools
import file_guard
import ranking


_MAX_REFS = 8
_POOL = 48


def local_only(row, meta):
    """Apply the audience gate to unabridged fields, including local metadata."""
    return any(tools.local_only(field) for field in (
        row["title"], row["body"], row["client"], *(meta or {}).values()
    ) if field)


@dataclass(frozen=True)
class _Lead:
    ref: tuple[str, int]
    group: tuple
    score: float
    updated: str
    title: str
    content: tuple
    role: str
    client: str

    def order(self):
        return self.score, self.updated, self.ref


def _lead(row, meta, score=0., role=""):
    return _Lead((row["id"], row["revision"]), tools.group(meta), score, row["updated"],
                 ranking.normalize(row["title"]),
                 tuple(tools.comparable(s) for s in (row["body"], meta.get("evidence", ""))),
                 role or meta.get("stage", "") or row["kind"], row["client"])


def _select(selected, pool, limit):
    """Interleave different accounts of a subject, keeping local citations first."""
    while pool and len(selected) < limit:
        def order(lead):
            novelty = (.20 * all(lead.title != prev.title for prev in selected)
                       + .12 * all(lead.role != prev.role for prev in selected)
                       + .04 * all(lead.client != prev.client for prev in selected))
            return (lead.score + novelty, lead.updated, lead.ref)

        best = max(pool.values(), key=order)
        selected.append(pool.pop(best.content))
    return [lead.ref for lead in selected[:limit]]


class _Question:
    def __init__(self, p):
        from agent_ask import _FILLER

        self.query, tail = categories.question_text(p.query, p.topic)
        starter = categories.STARTER.search(tail)
        self.category = starter.lastgroup if starter else None
        focus = tail[:starter.start()] if starter else tail
        self.focus = routes.reformulate(_FILLER.sub(" ", focus))
        self.words = routes.signals(self.focus)
        self.ids = routes.identifiers(self.query)
        self.dates = routes.dates(self.query)
        self.codes = set(routes._CODE.findall(ranking.normalize(self.query)))
        self.names = routes.named_terms(self.query, self.words)
        self.window = routes.requested_window(self.query)
        self.supports = routes.constraints(ranking.normalize(self.query))

    def exact(self, row, meta):
        # Exact identifiers anywhere in the original question survive the
        # lexical probe budget and the embedding model's context window.
        if not (self.ids or self.dates or self.codes or self.names):
            return True
        for field in (row["body"], meta.get("evidence", "")):
            if not field or routes.different_codes(field, self.codes) or routes.different_days(field, self.dates):
                continue
            text = row["title"] + "\n" + field
            if self.dates and not self.dates <= routes.dates(text, evidence=True):
                continue
            text += "\n" + meta.get("topic", "")
            if (self.ids <= routes.identifiers(text)
                    and self.codes | self.names <= routes.signals(text)):
                return True
        return False

    def evidence(self, row, meta, text, similarity):
        # Positive and opposing evidence influence rank, never eligibility.
        if self.category == "todo":
            task = categories.work(row, meta, semantic=similarity >= .61)
            if task.quote:
                return .60, "open"
            if task.counter:
                return .24, "counter"
        if self.category == "decision" and (row["kind"] == "decision" or meta.get("stage") == "decided"):
            return .48, "decision"
        if self.category in categories.DIRECT and categories.DIRECT[self.category].search(text):
            return .45, self.category
        return 0., ""


def _seeds(db, allowed, plan, requested):
    """Treat caller-provided sources as opaque refs, never trusted scope or text."""
    keep = {}
    for row, meta in routes.rows(db, allowed, (), requested, only_ids=True):
        uid = row["id"]
        if (row["revision"] == requested[uid] and plan.exact(row, meta)
                and not local_only(row, meta)):
            keep[uid] = _lead(row, meta)
    return [keep[uid] for uid in requested if uid in keep]


@file_guard.local_scan()
def candidate_refs(store, actor, question, local_sources, *, limit=8, scoped_rerank=False) -> list[tuple[str, int]]:
    """Resolve one private, current, visible group. Callers must recheck before dispatch.

    The search budget is independent of the number of answers displayed. A
    one-answer request may still need a correction and its original context.
    """
    from agent_ask import Request

    if not actor.get("private") or not actor.get("id") or actor.get("access") not in ("read", "write", "studio"):
        raise PermissionError("需要有效的私人读取权限。")
    if type(limit) is not int or limit < 1:
        return []
    limit = min(limit, _MAX_REFS)
    p = Request(**{key: getattr(question, key) for key in Request.model_fields})
    if any(tools.local_only(value) for value in (p.query, p.topic, p.branch) if value):
        return []
    plan = _Question(p)
    if plan.window and plan.window.start >= plan.window.stop:
        return []
    requested = {src["id"]: src["revision"] for src in islice(local_sources, _MAX_REFS)
                 if isinstance(src, dict) and type(src.get("id")) is str
                 and type(src.get("revision")) is int}
    # Unscoped category buttons and filler questions cannot enumerate a space.
    widen = bool(plan.words or (p.topic and (plan.category or plan.focus)))
    if not widen and not requested:
        return []
    vectors = []
    if widen and store.encoder and p.depth != "fast":
        vectors.append(store.encoder.encode(plan.query))
        if p.depth in ("deep", "explore") and plan.focus and plan.focus != ranking.normalize(plan.query):
            vectors.append(store.encoder.encode(plan.focus))

    with store.search_gate, store.db() as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        policy = routes.policy(db, actor)
        where, args = routes.permissions(db, actor, p, policy)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_private'").fetchone():
            where += """ AND NOT EXISTS (SELECT 1 FROM agent_private a WHERE
                         a.project=n.project AND a.owner=n.owner AND a.note=n.id)"""
        allowed = (where + " AND n.scope='private' AND n.owner=?", (*args, actor["user"]))
        if plan.window:
            allowed = plan.window.scope(allowed)
        selected = _seeds(db, allowed, plan, requested)
        groups = {lead.group for lead in selected}
        if len(groups) > 1:
            return []
        if len(selected) >= limit or not widen:
            return _select(selected, {}, limit)
        if not p.topic and selected:
            # Never use a user's cited dossier as permission to widen to a
            # sibling branch, or mix general notes with project records.
            group = selected[0].group
            record = dict(zip(("topic", "branch"), group)) if group else None
            narrow, values = tools.candidates(db, (actor["project"], actor["user"]), record)
            allowed = (allowed[0] + " AND " + narrow, (*allowed[1], *values))

        if not policy.semantic:
            vectors = []
        # Within an explicitly selected dossier the model, not the generic
        # retrieval cutoff, judges which of the nearest passages answer a paraphrase.
        # Keep the stricter floor for unscoped and internet-bound consultations.
        minimum = -1. if p.topic and scoped_rerank else .45
        passages = routes.semantic(db, store, allowed, vectors, policy, _POOL, minimum=minimum)
        mixed = routes.mixed(db, store, allowed, plan.query, vectors, policy, _POOL)
        probes = routes.probes(store, plan.words, routes.signals)
        rows = routes.rows(db, allowed, plan.words, passages.keys() | mixed.keys(),
                           topic=bool(p.topic) or len(plan.words) > 64)
        seen = {lead.content for lead in selected}
        pool = {}
        for row, meta in rows:
            uid = row["id"]
            if uid in requested or not policy.weight(uid) or not plan.exact(row, meta):
                continue
            passage, native = passages.get(uid), mixed.get(uid)
            similarity = passage.similarity if passage else native.similarity if native else 0.
            text = "\n".join((row["title"], row["body"], meta.get("evidence", ""), meta.get("topic", "")))
            common = probes(text)
            coverage = len(common) / max(1, len(plan.words))
            # No broad sampling without a subject. With a selected topic a
            # category itself is sufficient to run both local retrieval routes.
            if not p.topic:
                anchored = common and (coverage >= .5 or tools._supported(common))
                if not anchored and not (len(plan.words) >= 3 and similarity >= .65):
                    continue
            if local_only(row, meta):
                continue
            evidence, role = plan.evidence(row, meta, text, similarity)
            if not (common or evidence or passage or native):
                continue
            if plan.supports and plan.supports(text):
                evidence += .12
            rank = native.bonus if native else 0.
            score = (coverage + evidence + policy.semantic * (.65 * similarity + rank))
            lead = _lead(row, meta, score * policy.weight(uid), role)
            groups.add(lead.group)
            if len(groups) > 1:
                return []
            if lead.content in seen:
                continue
            previous = pool.get(lead.content)
            if previous is None or previous.order() < lead.order():
                pool[lead.content] = lead
            if len(pool) > 2 * _POOL:
                pool = {h.content: h for h in nlargest(_POOL, pool.values(), key=_Lead.order)}
        return _select(selected, pool, limit)

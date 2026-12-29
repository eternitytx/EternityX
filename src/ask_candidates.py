"""Bounded local evidence selection for Ask. No model dispatch or persisted queries."""

from dataclasses import dataclass
from heapq import nlargest
from itertools import islice
import json

import ask_categories as categories
from ask_passages import clean_probes, counter, local_only
import ask_routes as routes
import agent_tools as tools
import file_guard
import ranking
import project_alias


_MAX_REFS = 8
_LAN_REFS = 24
_POOL = 48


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
    links: tuple
    signals: frozenset

    @property
    def source(self):
        return {"id": self.ref[0]}  # Only IDs are needed by routes.linked_ids.

    def order(self):
        return self.score, self.updated, self.ref


def _lead(row, meta, score=0., role="", signals=()):
    return _Lead((row["id"], row["revision"]), tools.group(meta), score, row["updated"],
                 ranking.normalize(row["title"]),
                 tuple(tools.comparable(s) for s in (row["body"], meta.get("evidence", ""))),
                 role or meta.get("stage", "") or row["kind"], row["client"],
                 tuple(json.loads(row["related"] or "[]")), frozenset(signals))


def _select(selected, pool, limit):
    """Interleave different accounts of a subject, keeping local citations first."""
    while pool and len(selected) < limit:
        seen = set().union(*(lead.signals for lead in selected))

        def order(lead):
            novelty = (.20 * all(lead.title != prev.title for prev in selected)
                       + .12 * all(lead.role != prev.role for prev in selected)
                       + .04 * all(lead.client != prev.client for prev in selected))
            # A crowd of near-identical hits should not exhaust the room for
            # every independent probe and the opposing account.
            fresh = bool(selected and lead.signals - seen)
            original = not selected and "original" in lead.signals
            return (original, fresh, lead.score + novelty, lead.updated, lead.ref)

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


def _screen(db):
    """Non-dispatched decision metadata can still restrict its entire revision."""
    fields = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r02_fields'").fetchone()

    def visible(row, meta):
        if local_only(row, meta):
            return False
        return not fields or not any(tools.local_only(value) for (value,) in db.execute(
            """SELECT x.value FROM r02_fields f, json_tree(f.payload) x
               WHERE f.note=? AND f.revision=? AND x.type='text'""", tools.ref(row)))

    return visible


def _seeds(db, allowed, plan, requested, visible):
    """Treat caller-provided sources as opaque refs, never trusted scope or text."""
    keep = {}
    for row, meta in routes.rows(db, allowed, (), requested, only_ids=True):
        uid = row["id"]
        if row["revision"] == requested[uid] and plan.exact(row, meta) and visible(row, meta):
            keep[uid] = _lead(row, meta)
    return [keep[uid] for uid in requested if uid in keep]


def _anchored(words, common, similarity):
    return ((common and (len(common) * 2 >= len(words) or tools._supported(common)))
            or (len(words) >= 3 and similarity >= .65))


def _related(db, actor, allowed, roots, plan, visible, requested):
    """One hop from strong results, rechecking both endpoints of an explicit edge."""
    if not roots:
        return
    links = routes.linked_ids(db, actor, roots)
    for row, meta in routes.rows(db, allowed, (), links, only_ids=True):
        uid = row["id"]
        if uid in requested or tools.group(meta) != roots[0].group:
            continue
        if not plan.exact(row, meta) or not visible(row, meta):
            continue
        reverse = json.loads(row["related"] or "[]")
        if any(uid in root.links or root.ref[0] in reverse for root in roots):
            yield row, meta


@file_guard.local_scan()
def candidate_refs(store, actor, question, local_sources, *, limit=8, scoped_rerank=False,
                   probes=()) -> list[tuple[str, int]]:
    """Resolve one current private group. Recheck originals before dispatch.

    Only LAN reranking can use up to three additional queries and 24 refs.
    All variants and graph leads must still satisfy the original constraints.
    """
    from agent_ask import Request

    if not actor.get("private") or not actor.get("id") or actor.get("access") not in ("read", "write", "studio"):
        raise PermissionError("需要有效的私人读取权限。")
    if type(limit) is not int or limit < 1:
        return []
    lan = scoped_rerank is True
    limit = min(limit, _LAN_REFS if lan else _MAX_REFS)
    p = Request(**{key: getattr(question, key) for key in Request.model_fields})
    if any(tools.local_only(value) for value in (p.query, p.topic, p.branch) if value):
        return []
    plan = _Question(p)
    if plan.window and plan.window.start >= plan.window.stop:
        return []
    requested = {src["id"]: src["revision"] for src in islice(local_sources, _MAX_REFS)
                 if isinstance(src, dict) and type(src.get("id")) is str
                 and type(src.get("revision")) is int}
    # A model's suggestions cannot make a subjectless request enumerable.
    widen = bool(plan.words or (p.topic and (plan.category or plan.focus)))
    if not widen and not requested:
        return []
    variants = clean_probes(plan.query, probes) if lan and widen else ()
    terms = [routes.signals(routes.reformulate(ranking.normalize(v))) for v in variants]
    words = plan.words.union(*terms)
    vectors, extra = [], []
    if widen and store.encoder and p.depth != "fast":
        vectors.append(store.encoder.encode(plan.query))
        if p.depth in ("deep", "explore") and plan.focus and plan.focus != ranking.normalize(plan.query):
            vectors.append(store.encoder.encode(plan.focus))
        extra = [store.encoder.encode(v) for v in variants]

    alias = (project_alias.search_name(store.root, actor, plan.query, store.encoder)
             if vectors and not p.topic else None)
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
        visible = _screen(db)
        selected = _seeds(db, allowed, plan, requested, visible)
        groups = {lead.group for lead in selected}
        if len(groups) > 1:
            return []
        if lan:
            unique = {}
            for lead in selected:
                unique.setdefault(lead.content, lead)
            selected = list(unique.values())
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
            vectors, extra = [], []
        # Retain the original shortlist even if a reformulation is a poor fit.
        minimum = -1. if p.topic and lan else .45
        passages, mixed, added = routes.combined(
            db, store, allowed, plan.query, vectors, policy, _POOL, _POOL,
            minimum=minimum, extra=extra, alias=alias)
        ids = set(passages).union(mixed, *added)
        overlap = routes.probes(store, words, routes.signals)
        rows = routes.rows(db, allowed, words, ids, topic=bool(p.topic) or len(words) > 64)
        seen = {lead.content for lead in selected}
        pool = {}

        def consider(row, meta, *, linked=False):
            uid = row["id"]
            passage, native = passages.get(uid), mixed.get(uid)
            similarity = passage.similarity if passage else native.similarity if native else 0.
            text = "\n".join((row["title"], row["body"], meta.get("evidence", ""), meta.get("topic", "")))
            match = overlap(text)
            common = plan.words & match
            coverage = len(common) / max(1, len(plan.words))
            strong = _anchored(plan.words, common, similarity)
            signals = set()
            if lan and strong:
                signals.add("original")
            supplement = 0.
            for i, hints in enumerate(terms):
                other = hints & match
                hit = added[i].get(uid) if added else None
                sim = hit.similarity if hit else 0.
                if _anchored(hints, other, sim) or ((p.topic or selected) and sim >= .61):
                    signals.add(i)
                    supplement = max(supplement, len(other) / max(1, len(hints)), policy.semantic * sim)
            if not (p.topic or strong or signals or linked):
                return
            evidence, role = plan.evidence(row, meta, text, similarity)
            if not (common or evidence or passage or native or signals or linked):
                return
            if plan.supports and plan.supports(text):
                evidence += .12
            if linked:
                signals.add("linked")
            if lan and (signals or common or evidence) and counter(text, todo=plan.category == "todo"):
                signals.add("counter")
            rank = native.bonus if native else 0.
            score = (coverage + evidence + policy.semantic * (.65 * similarity + rank)
                     + .75 * supplement + .38 * linked)
            lead = _lead(row, meta, score * policy.weight(uid), role, signals)
            groups.add(lead.group)
            if lead.content in seen:
                return
            previous = pool.get(lead.content)
            if previous is None or previous.order() < lead.order():
                pool[lead.content] = lead
            if len(pool) > 2 * _POOL:
                ordered = sorted(pool.values(), key=_Lead.order, reverse=True)
                representatives = {}
                for item in ordered:
                    for signal in item.signals:
                        representatives.setdefault(signal, item)
                pool.clear()
                pool.update((h.content, h) for h in (*ordered[:_POOL], *representatives.values()))

        for row, meta in rows:
            uid = row["id"]
            if (uid in requested or not policy.weight(uid) or not plan.exact(row, meta)
                    or not visible(row, meta)):
                continue
            consider(row, meta)
            if len(groups) > 1:
                return []
        if lan:
            direct = (h for h in pool.values() if "original" in h.signals)
            roots = (selected + nlargest(3, direct, key=_Lead.order))[:3]
            for row, meta in _related(db, actor, allowed, roots, plan, visible, requested):
                if policy.weight(row["id"]):
                    consider(row, meta, linked=True)
        return _select(selected, pool, limit)

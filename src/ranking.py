"""Chinese/Latin tokenization and bounded rank fusion for the local BGE index."""

from collections import Counter, OrderedDict
from math import log
import re
import time
import unicodedata

import numpy as np


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


def terms(text):
    parts = re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", normalize(text))
    return set(
        x
        for p in parts
        for x in ([p] if p.isascii() or len(p) == 1 else [p[i : i + 2] for i in range(len(p) - 1)])
    )


_ASSIGNMENT = re.compile(
    r"(?<![a-z0-9_])([a-z][a-z0-9_]{1,31})[ \t]*(?:=|:|为|是)[ \t]*"
    r"(-?\d{1,12}(?:[.]\d{1,8})?|true|false)(?![a-z0-9_]|[.]\d)"
)


def assignments(text):
    """Keep a literal field and its value together, even when a list contains many numbers."""
    return set(_ASSIGNMENT.findall(normalize(text)))


def _phrases(query, words):
    """Adjacent overlapping query terms, without crossing punctuation."""
    for match in re.finditer(r"(?=([\u3400-\u9fff]{3}))", query):
        phrase = match[1]
        if phrase[:2] in words and phrase[1:] in words:
            yield phrase


class _Details:
    """Ephemeral query evidence, computed only from the current authorized lexical hits.

    Preserve raw vector scores and eligibility. Common terms should not outrank
    an uncommon, contiguous detail just because the title repeats the topic.
    """
    def __init__(self, query, words, alias):
        self.bindings = assignments(query)
        labels = terms(alias.name) | terms(alias.former) if alias else set()
        self.words = {w for w in words - labels if len(w) >= 2 and not w.isdecimal()}
        self.phrases = {}
        for phrase in _phrases(query, self.words):
            self.phrases.setdefault(phrase[:2], set()).add(phrase)
        self.df = Counter()
        self.matches = {}
        self.bound = {}

    def add(self, uid, heading, content, all_terms):
        present = self.words & all_terms
        if not present:
            return
        if self.bindings and all(k in present for k, _ in self.bindings):
            # Prefer co-located evidence and remember only related field
            # names, never their values or the underlying text.
            for line in content.splitlines():
                pairs = set(_ASSIGNMENT.findall(line))
                if self.bindings <= pairs:
                    self.bound.setdefault(uid, set()).update(k for k, _ in pairs)
        phrases = [(w, p[1:]) for w in present for p in self.phrases.get(w, ())
                   if p[1:] in present and (p in content or p in heading)]
        self.df.update(present)
        self.matches[uid] = present, phrases

    def witnesses(self, scored):
        """Keep the best direct hit. Offer one complementary source before
        spending the remaining context on repetitions of the same fields.
        """
        if not self.bound:
            return
        hits = [hit for hit in scored if hit[1] in self.bound and hit[2] >= .52]
        if not hits:
            return
        first = hits[0]
        fields = self.bound[first[1]]
        for index, hit in enumerate(hits):
            if hit[2] >= first[2] - .08 and self.bound[hit[1]] - fields:
                hits.insert(1, hits.pop(index))
                break
        yield from hits

    def boosts(self):
        total = len(self.matches)
        if total < 8:
            return dict.fromkeys(self.bound, .16)
        scale = log(total + 1)
        weights = {k: 1. - log(count + 1) / scale for k, count in self.df.items()}
        result = {}
        for uid, (present, phrases) in self.matches.items():
            best = sorted((weights[w] for w in present), reverse=True)
            phrase = max(((weights[a] + weights[b]) / 2 for a, b in phrases), default=0.)
            result[uid] = .08 * best[0] + .04 * sum(best[1:3]) + .085 * phrase
            if uid in self.bound:
                result[uid] += .16
        return result


def fragments(title, body):
    """Retain the end of a long memory; avoid a silent single-context truncation."""
    yield title + " " + body[:340]
    for start in range(300, len(body) - 40, 300):
        yield title + " " + body[start : start + 340]


def excerpt_bounds(body, query, chunk, limit, *, supports=None):
    """Prefer the matched window. Keep the semantic fallback when no lexical term is present."""
    if len(body) <= limit:
        return 0, len(body)
    content_limit = limit - 2
    q = normalize(query)
    probes = terms(q)
    phrases = set(_phrases(q, probes)) if len(probes) <= 64 else set()

    def score(start):
        piece = body[start : start + content_limit]
        folded = normalize(piece)
        return (
            bool(supports and supports(piece)),
            bool(q) and q in folded,
            len(terms(folded) & probes) + sum(p in folded for p in phrases),
            -abs(start - (chunk * 300 - 75)),
        )

    candidates = {max(0, min(len(body) - content_limit, i - 75)) for i in range(0, len(body), 300)}
    best = max(candidates, key=score)
    return best, best + content_limit


def excerpt_at(body, start, end):
    return ("…" if start else "") + body[start:end] + ("…" if end < len(body) else "")


def excerpt(body, query, chunk, limit=500, *, supports=None):
    return excerpt_at(body, *excerpt_bounds(body, query, chunk, limit, supports=supports))


def lexical_features(title, body):
    return normalize(title), normalize(body), terms(title), terms(title + " " + body)


def _long_probe(wanted):
    """Exact intersection with terms(), without materializing all bigrams."""
    pairs = tuple(t for t in wanted if len(t) == 2 and not t.isascii())
    latin = any(t.isascii() for t in wanted)
    single = any(len(t) == 1 and not t.isascii() for t in wanted)

    def matched(normalized):
        hits = {p for p in pairs if p in normalized}
        if latin:
            hits.update(t for t in re.findall(r"[a-z0-9_]+", normalized) if t in wanted)
        if single:
            # A one-character term exists only for a standalone CJK run.
            hits.update(t for t in re.findall(r"(?<![\u3400-\u9fff])[\u3400-\u9fff](?![\u3400-\u9fff])",
                                              normalized) if t in wanted)
        return hits

    def probe(title, body):
        heading, content = normalize(title), normalize(body)
        title_terms = matched(heading)
        return heading, content, title_terms, title_terms | matched(content)

    return probe


_CACHE_ITEM_LIMIT = 2048


def feature_cache():
    # Store.search serializes access. Keep the previous 1024 x 2048 character
    # budget, charging at least 512 per entry to cap object overhead too.
    cache = OrderedDict()
    remaining = 1024 * 2048

    def clear():
        nonlocal remaining
        cache.clear()
        remaining = 1024 * 2048

    def features(title, body):
        nonlocal remaining
        size = max(512, len(title) + len(body))
        if size > _CACHE_ITEM_LIMIT:
            return lexical_features(title, body)
        key = (title, body)
        if key in cache:
            cache.move_to_end(key)
            return cache[key][1]
        while remaining < size:
            _, (cost, _) = cache.popitem(last=False)
            remaining += cost
        value = lexical_features(title, body)
        cache[key] = (size, value)
        remaining -= size
        return value

    features.clear = clear
    features.long_probe = _long_probe
    return features


def _identity(actor):
    return tuple(actor.get(k) for k in (
        "project", "user", "id", "client", "access", "private", "network", "auto", "expires"
    ))


def require_reader(db, actor):
    """Recheck a credential in the read snapshot, including revocation during embedding."""
    who = actor["project"], actor["user"]
    if actor["access"] not in ("studio", "read", "write"):
        raise PermissionError("缺少读取权限。")
    if not actor.get("id"):
        # Server-internal projections do not impersonate an issued client.
        if db.execute("SELECT 1 FROM members WHERE project=? AND user=?", who).fetchone():
            return
        raise PermissionError("该空间已不可用。")
    row = db.execute("""
        SELECT c.client,c.access,c.private,c.auto,c.expires,
               EXISTS(SELECT 1 FROM network_grants WHERE client_id=c.id) network
        FROM clients c JOIN members m ON m.project=c.project AND m.user=c.user
        WHERE c.project=? AND c.user=? AND c.id=? AND (c.expires=0 OR c.expires>?)
    """, (*who, actor["id"], time.time())).fetchone()
    if not row or any(row[key] != actor.get(key) for key in row.keys()):
        raise PermissionError("客户端凭证已失效或权限已变化，请重新授权。")
    return _identity(actor)


def bind_reader(db, actor, features, vectors, checked):
    """One reader's caches, used only under Store.search_gate."""

    def reset():
        vectors.snapshot = None
        vectors.reader = None
        features.reader = None
        features.clear()
        checked.clear()

    try:
        identity = require_reader(db, actor)
    except PermissionError:
        reset()
        raise
    if identity is None or vectors.reader != identity:
        reset()
        vectors.reader = identity
        features.reader = identity
        vectors.clear_local = (features.clear, checked.clear)


class VectorIndex:
    """Reuse one packed view only while the authorized IDs and revisions still match."""

    def __init__(self):
        self.snapshot = None
        self.reader = None
        self.clear_local = ()

    def _discard(self):
        if self.snapshot is not None:
            self.snapshot = None
            for clear in self.clear_local:
                clear()

    def batches(self, db, candidates, model, dims, *, reader=None):
        where, args = candidates
        source = (
            " FROM notes AS n JOIN indexdb.vectors AS v ON v.id=n.id WHERE "
            + where
            + " AND v.rev=n.revision AND v.model=? ORDER BY n.id"
        )
        params = (*args, model)
        # The caller holds one transaction across eligibility and materialization.
        keys = tuple(
            map(
                tuple,
                db.execute("SELECT n.id,n.revision,length(v.v)" + source + " LIMIT 4097", params),
            )
        )
        if not keys:
            self._discard()
            return
        # Recheck the ordered ID/revision set above even on a hit. The SQL
        # spelling itself is irrelevant only for a verified client. Unbound
        # callers stay partitioned by their exact scope.
        scope = reader if reader is not None else (where, args)
        key = (model, dims, keys, scope)
        snapshot = self.snapshot
        if snapshot is not None and key == snapshot[0]:
            yield snapshot[1]
            return
        self._discard()
        cacheable = len(keys) <= 4096 and sum(row[2] for row in keys) <= 16 * 1024**2
        records = db.execute("SELECT n.id,v.v" + source, params)
        while batch := records.fetchmany(len(keys) if cacheable else 384):
            matrices = [np.frombuffer(row[1], dtype="<f4").reshape(-1, dims) for row in batch]
            spans = [(row[0], len(matrix)) for row, matrix in zip(batch, matrices)]
            packed = spans, np.concatenate(matrices, axis=0)
            if cacheable:
                self.snapshot = key, packed
            yield packed


def rank(db, candidates, query, embedding, limit, model, features, vectors, *, trace=None, admit=None, reader=None,
         probes=(), semantic_weight=1., alias=None, scorer=None):
    """Eligibility has already been restricted in SQL. Never rank private rows outside that set."""
    start = time.perf_counter_ns()
    qset = terms(query)
    normalized = normalize(query)
    # Auxiliary probes never change the SQL scope, the original mandatory terms,
    # the authority of a project anchor, or the admission checks on the final passage.
    expansions = {}
    for phrase, vector in probes:
        overlap = terms(phrase) & qset
        if not overlap:
            continue
        for _, uid, sim, lex, chunk in rank(
                db, candidates, phrase, vector, 12, model, features, vectors, reader=reader):
            if lex and sim >= .52 and sim > expansions.get(uid, (0,))[0]:
                expansions[uid] = (sim, chunk, overlap)
    historical = set()
    alternate = terms(alias.phrase) if alias else set()
    keys = set(sorted(qset)[:64])
    if alias:
        keys.update(terms(alias.former))
        if admit is not None:
            admit.search_alias = alias
    boolean = " OR ".join('"' + term + '"' for term in sorted(keys))
    lexical = {}
    watch = len(qset) <= 64 and (len(qset) >= 4 or assignments(normalized))
    details = _Details(normalized, qset, alias) if watch else None
    if boolean:
        sql, args = candidates
        fields = "n.id,n.title,n.body" + (",n.owner,n.scope,n.project" if alias else "")
        sql = (
            f"SELECT {fields} FROM notes AS n WHERE "
            + sql
            + " AND n.id IN (SELECT id FROM keywords WHERE keywords MATCH ?)"
        )
        # Only the default Store cache opts in. Ask's custom feature function
        # and large queries keep their original behavior.
        can_probe = not alias and len(qset) <= 64 and getattr(features, "long_probe", None) is _long_probe
        probe = None
        for entry in db.execute(sql, (*args, boolean)):
            uid, title, body = entry[:3]
            extract = features
            if can_probe and len(title) + len(body) > _CACHE_ITEM_LIMIT:
                if probe is None:
                    probe = _long_probe(qset)
                extract = probe
            heading, content, title_terms, all_terms = extract(title, body)
            wanted, phrase = qset, normalized
            if alias and alias.matches(entry, heading + " " + content):
                historical.add(uid)
                wanted, phrase = alternate, normalize(alias.phrase)
            if details:
                details.add(uid, heading, content, all_terms)
            exact = phrase in heading
            literal = phrase in content
            coverage = len(wanted & all_terms) / max(len(wanted), 1)
            title_match = len(wanted & title_terms) / max(len(wanted), 1)
            lexical[uid] = (
                0.12 + 0.18 * coverage + 0.14 * title_match + 0.34 * exact + 0.19 * literal
            )
    boosts = details.boosts() if details else {}
    lex_done = time.perf_counter_ns()
    scanned = 0
    scored = []
    topics = []
    priority = getattr(admit, "priority", {})
    requested = {}
    if reader is None:
        reader = getattr(features, "reader", None)
    for spans, matrix in vectors.batches(db, candidates, model, len(embedding), reader=reader):
        scanned += len(spans)
        original = (scorer(spans, matrix) if scorer is not None
                    else np.einsum("ij,j->i", matrix, embedding, optimize=False))
        alternate_scores = None
        offset = 0
        for uid, size in spans:
            similarity = original
            if uid in historical:
                if alternate_scores is None:
                    alternate_scores = np.einsum("ij,j->i", matrix, alias.vector, optimize=False)
                similarity = alternate_scores
            title_sim = float(similarity[offset])
            matches = similarity[offset + 1 : offset + size]
            chunk = int(np.argmax(matches)) if size > 2 else 0
            sim = float(matches[chunk])
            offset += size
            lex = lexical.get(uid, 0)
            extra = expansions.get(uid)
            if extra and lex and sim >= .28 and extra[0] > sim and uid not in priority:
                title, body = db.execute("SELECT title,body FROM notes WHERE id=?", (uid,)).fetchone()
                if terms(title + " " + body) & extra[2]:
                    sim, chunk = .45 * sim + .55 * extra[0], extra[1]
                    if trace is not None:
                        trace["reranked"] = trace.get("reranked", 0) + 1
            hit = (sim + lex, uid, sim, bool(lex), chunk)
            if uid in priority:
                requested[uid] = hit
            if title_sim >= 0.52:
                topics.append((title_sim, hit))
            if not lex and sim < 0.52:
                continue
            if 0 < lex < 0.17 and sim < 0.36:
                continue
            scored.append(hit)
    # Preserve the best passage and interleave distinct title matches.
    # The original passage score still gates automatic context inclusion.
    scored_at = time.perf_counter_ns()
    # Keep the original cutoff and use raw tuples to break ties. Order
    # each stream once, regardless of the number of active signals.
    if semantic_weight != 1. or boosts:
        def bonus(hit):
            return boosts.get(hit[1], 0.) if hit[2] >= .42 else 0.

        cutoff = max(scored)[0] - .35 if scored else 0
        scored.sort(key=lambda hit: (hit[0] + (semantic_weight - 1.) * hit[2] + bonus(hit), hit), reverse=True)
        topics.sort(key=lambda item: (item[0] + bonus(item[1]), item), reverse=True)
    else:
        scored.sort(reverse=True)
        topics.sort(reverse=True)
        cutoff = scored[0][0] - .35 if scored else 0
    # Automatic context checks the original record before spending a slot.
    # Continue the same streams after a rejection, without a new SQL/vector search.
    pool = scored if admit else scored[:limit]
    passages = (r for r in pool if r[3] or r[0] >= cutoff)
    # An unqualified title must not take the place of a matching
    # field/value pair. Still refill from both streams after a veto.
    headings = (r for _, r in topics)
    exact_fields = details.witnesses(scored) if details else ()
    if trace is not None:
        # The admission budget can now reserve space for actual candidates
        # without clipping a sole match to accommodate nonexistent neighbors.
        trace["candidates"] = len({hit[1] for hit in scored}.union(requested, (hit[1] for _, hit in topics)))
    seen = set()
    result = []
    # A verified project reference may be present only in metadata. Never
    # invent a similarity score or a lexical match for such a reference.
    for uid in priority:
        if len(result) == limit or getattr(admit, "exhausted", False):
            break
        if uid in requested:
            seen.add(uid)
            if admit(requested[uid]):
                result.append(requested[uid])
    for hit in exact_fields:
        if len(result) == limit or getattr(admit, "exhausted", False):
            break
        if hit[1] not in seen:
            seen.add(hit[1])
            if admit is None or admit(hit):
                result.append(hit)
    while len(result) < limit and not getattr(admit, "exhausted", False):
        before = len(result)
        for stream in (passages, headings):
            for hit in stream:
                if hit[1] not in seen:
                    seen.add(hit[1])
                    if admit is not None and not admit(hit):
                        if getattr(admit, "exhausted", False):
                            break
                        continue
                    result.append(hit)
                    break
            if len(result) == limit or getattr(admit, "exhausted", False):
                break
        if len(result) == before:
            break
    fill_spare = getattr(admit, "fill_spare", None)
    if fill_spare is not None and len(result) < limit:
        result.extend(fill_spare(limit - len(result)))
    if trace is not None:
        # Passage and heading candidates overlap. Count each note only once.
        trace.update(
            indexed=scanned, lexical=len(lexical), passages=len(scored), headings=len(topics),
            ranked=len(seen),
            lexical_us=(lex_done - start) // 1000,
            scoring_us=(scored_at - lex_done) // 1000,
            ranking_us=(time.perf_counter_ns() - scored_at) // 1000 - trace.get("screen_us", 0),
        )
    return result

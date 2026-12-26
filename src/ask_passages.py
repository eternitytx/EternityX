"""Select verbatim spans from already authorized Ask revisions. No model or storage."""

from bisect import bisect_left, bisect_right
from collections import Counter
from itertools import islice, zip_longest
from math import fsum
import re

import agent_tools as tools
import ask_categories as categories
import ask_routes as routes
import ask_safe
import file_guard
import project_evidence
import ranking


def local_only(row, meta):
    """Apply audience restrictions before extracting any part of a source."""
    return any(tools.local_only(field) for field in (
        row["title"], row["body"], row["client"] if "client" in row.keys() else "",
        *(meta or {}).values()
    ) if field)


def clean_probes(query, probes):
    """Untrusted reformulations can supply text, never scope or filter changes."""
    seen = {ranking.normalize(query)}
    result = []
    if isinstance(probes, (str, bytes)):
        return ()
    for value in islice(probes or (), 3):
        if type(value) is not str or len(value) > 400 or len(value.strip()) < 2:
            continue
        key = ranking.normalize(value)
        if key not in seen and not tools.local_only(value):
            result.append(value.strip())
            seen.add(key)
    return tuple(result)


def counter(text, *, todo=False):
    """Rank possible qualifications for review. This does not establish a conflict."""
    return bool(project_evidence._NEGATIVE.search(text) or project_evidence._PENDING.search(text)
                or ask_safe._CONTEXT.search(text) or (todo and categories._closed(text)))


_BOUNDARY = re.compile(r"[。！？!?；;\r\n]+|\.(?=\s|$)")


def _windows(body, width):
    """Overlap long sentences and snap to nearby boundaries using original offsets."""
    edges = [0, *(m.end() for m in _BOUNDARY.finditer(body)), len(body)]
    last = len(body) - width
    # A long but intact sentence can fall across every regular grid cell.
    starts = set(range(0, last, max(1, width // 3)))
    starts.add(last)
    starts.update(min(a, last) for a, b in zip(edges, edges[1:]) if width // 2 < b - a <= width)
    previous = None
    for left in sorted(starts):
        right = left + width
        a, b = edges[bisect_left(edges, left)], edges[bisect_right(edges, right) - 1]
        span = (a if a - left <= width // 4 else left, b if right - b <= width // 4 else right)
        if span != previous:
            yield span
        previous = span


class _Focus:
    def __init__(self, query, probes):
        normalized = ranking.normalize(query)
        self.terms = [ranking.terms(routes.reformulate(ranking.normalize(q))) for q in (query, *probes)]
        self.ids = routes.identifiers(query)
        self.codes = set(routes._CODE.findall(normalized))
        self.dates = routes.dates(query)
        self.supports = routes.constraints(normalized)
        self.todo = bool(categories._OPEN.search(query))

    def choices(self, body, width):
        if len(body) <= width:
            yield 0, len(body)
            return
        # Leave both ends eligible when a note is only slightly longer than
        # the window and the correction is separated from the first claim.
        width = min(width, len(body) // 2)
        spans = []
        frequency = Counter()
        for start, stop in _windows(body, width):
            piece = body[start:stop]
            if (not piece.strip() or routes.different_codes(piece, self.codes)
                    or routes.different_days(piece, self.dates)):
                continue
            terms = ranking.terms(piece)
            frequency.update(terms)
            spans.append((start, stop, terms))

        ranked = []
        for start, stop, terms in spans:
            piece = body[start:stop]
            # Repeated headers/footers should not drown out a single late receipt.
            scores = [fsum(1 / frequency[t] for t in words & terms) / max(1, len(words))
                      for words in self.terms]
            match = scores[0] + .8 * max(scores[1:], default=0.)
            exact = (len(self.ids & routes.identifiers(piece)) if self.ids else 0)
            if self.codes:
                exact += len(self.codes & routes.signals(piece))
            if self.dates:
                exact += len(self.dates & routes.dates(piece, evidence=True))
            qualification = counter(piece, todo=self.todo)
            attribute = bool(self.supports and self.supports(piece))
            variety = fsum(1 / frequency[t] for t in terms) / max(1, len(terms))
            score = exact + match + .08 * qualification + .08 * attribute + .03 * variety
            ranked.append((score, qualification, start, stop, bool(exact or match or qualification or attribute)))

        # Reserve a place for a remote correction or closure. A single window
        # can never certify an entire longer source, even with high overlap.
        chosen = []
        while ranked and len(chosen) < 3:
            need_counter = bool(chosen) and not any(c[1] for c in chosen)
            best = max(ranked, key=lambda c: (need_counter and c[1], c))
            _, _, start, stop, _ = best
            chosen.append(best)
            yield start, stop
            ranked = [c for c in ranked if c[4] and (c[3] <= start or c[2] >= stop)]


@file_guard.local_scan()
def select(notes, query, probes=(), *, budget=6000, limit=12):
    """Return bounded direct slices; budget counts body characters, before JSON packing.

    Inputs are the caller's full, authorized notes in retrieval order. Each
    _start is a Python character index. A caller must treat omitted sources
    and every _partial span as incomplete evidence, including at limit=1.
    """
    if (type(budget) is not int or type(limit) is not int or min(budget, limit) < 1
            or not query.strip() or tools.local_only(query)):
        return []
    focus = _Focus(query, clean_probes(query, probes))
    eligible = []
    groups = set()
    for note in notes:
        meta = note.get("record") or {}
        if (note.get("scope", "private") != "private" or note.get("status", "active") != "active"
                or not note["body"].strip() or local_only(note, meta)):
            continue
        groups.add((note.get("project"), note.get("owner"), meta.get("topic", ""), meta.get("branch", "")))
        eligible.append(note)
    if len(groups) != 1:
        return []
    # Let short notes travel intact. Reserve space for a second window when
    # one long note would otherwise consume a small budget on its first hit.
    slots = min(limit, sum(1 + (len(n["body"]) > budget) for n in eligible))
    width = min(480, budget, max(96, budget // slots))
    sources = [(n, focus.choices(n["body"], width)) for n in eligible]
    result, seen = [], set()
    for batch in zip_longest(*(choices for _, choices in sources)):
        for (note, _), span in zip(sources, batch):
            if span is None:
                continue
            start, stop = span
            body = note["body"][start:stop]
            key = (tools.comparable(body), (note.get("record") or {}).get("evidence", ""))
            if len(body) > budget or key in seen:
                continue
            seen.add(key)
            result.append(dict(note, body=body, _start=start, _partial=len(body) < len(note["body"])))
            budget -= len(body)
            if len(result) >= limit or not budget:
                return result
    return result

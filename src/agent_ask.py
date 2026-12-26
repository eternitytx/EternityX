"""A local, extractive question reader. No agent jobs, search audit or model providers."""

from collections import Counter
from functools import partial
from heapq import nlargest
import json
import re
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

import agent_tools as tools
import ask_routes as routes
import ask_safe
from ask_trace import Trace
import project_evidence
import ranking


class Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    query: str = Field(min_length=2, max_length=400)
    limit: int = Field(default=6, ge=1, le=8)
    topic: str = Field(default="", max_length=80)
    branch: str = Field(default="", max_length=120)
    depth: Literal["auto", "fast", "smart", "deep", "explore"] = Field(
        default="auto", exclude_if=lambda value: value == "auto"
    )

    @model_validator(mode="after")
    def validate_selection(self):
        if any(re.search(r"[\x00-\x1f\x7f]", text) for text in (self.topic, self.branch)):
            raise ValueError("主题或分支格式无效")
        self.query, self.topic, self.branch = self.query.strip(), self.topic.strip(), self.branch.strip()
        if len(self.query) < 2 or (self.branch and not self.topic):
            raise ValueError("提问至少两个字，指定分支时必须填写主题")
        return self


_STAGE = {
    "unknown": "阶段未知", "proposed": "提议", "decided": "决定", "implemented": "实现记录",
    "tested": "测试记录", "released": "发布记录", "accepted": "验收记录",
}
_INTENT = {
    "released": r"发布|上线|\b(?:released?|deployed)\b",
    "accepted": r"验收", "tested": r"测试|验证|\btest(?:ed)?\b", "implemented": r"实现|交付|完成",
    "decided": r"决定|决策", "proposed": r"计划|提议|打算",
}
# A release plan is a subject, not a request to confirm a release.
_RELEASE_PLAN = re.compile(r"(?:上线|发布)的?(?:计划|安排)|(?:计划|安排)(?:上线|发布)")
_MILESTONES = {"accepted", "tested", "released", "implemented"}
_SCHEDULED = re.compile(r"排期|安排|定于|定在|改到|改为|改至|暂定|预计|计划|每(?:周|星期|月|天|日)|"
                        r"将于|拟于|预定|原定|准备|打算|即将|将要|将会|(?:拟|将|待)(?:在|完成|通过|验收|测试|上线|发布)|"
                        r"明(?:天|日|早|晚|年)|后天|下(?:个)?(?:周|星期|礼拜|月|季度)")
_UNSET = re.compile(r"取消|作废|尚未|未定|待定|不再|暂缓|延期|推迟|改期|原定|已完成|已通过|[?？]")
_RESULT = re.compile(r"已(?:经)?(?:于|验收|发布|上线|实现|交付|部署)|通过|完成|成功|合格|回执|签收|签字")
_DENIAL = re.compile(r"(?:没(?:有)?|未)(?:能|过|验收|完成|通过|上线|发布|测试|交付|实现)|不(?:合格|予通过|通过|达标)|"
                     r"暂缓|延期|推迟|改期|取消|作废|撤回|撤销|驳回|拒绝|失败|回滚")
_OTHER_STAGE = re.compile(r"验收|测试|验证|回归|发布|上线|实现|开发|部署|投产|交付")
_CLAUSES = re.compile(r"[,，。;；!！\n]|(?:但是|但|然而|不过|而)(?=[^，。；\n]{0,12}(?:验收|测试|验证|发布|上线|交付|实现))")
_PHASE = re.compile(r"第?([\d〇零一二三四五六七八九十百两]+(?:期|轮|批|阶段|版))")
_DAY = re.compile(r"(?:周|星期|礼拜)([一二三四五六日天])|(?:昨|今|明|后)天")
_LINK = re.compile(r"(?:随后|稍后|后来|后续|现在|目前|实际|结果|最终|结论|原定|已经|依然|仍然|本次|排期|计划|"
                   r"[该此现已又被也仍后但却再并才还的\s])*")
_HABIT = re.compile(r"习惯(?=是|如何|怎样|什么|[?？]|$)")
_ROUTINE = re.compile(r"习惯|偏好|通常|总是|一般会|固定|定期|每(?:次|隔|天|日|周|月|年|星期)")
# These are questions about a category within a subject, not subject keywords
# or requests to certify an implementation. Keep any preceding subject intact.
_CATEGORY = re.compile(
    r"(?:(?:还有|有)?哪些(?P<todo>待办)(?:事项)?|(?:最近|最新)?有哪些(?P<decision>决定|决策)|"
    r"(?:上次)?(?:约定的)?(?P<scope>交付范围)是什么)\s*[?？]?$"
)
_CATEGORY_TEXT = {
    "todo": re.compile(r"(?<!无)(?<!没有)(?<!完成)待办(?!(?:事项|清单|列表)?[\s:：]*(?:无|暂无|已完成|已清空|清零))"),
    "decision": re.compile(r"(?<!未)(?<!没有)(?:决定|决策)(?![?？])|敲定|确定采用"),
    "scope": re.compile(r"交付的?(?:范围|内容|清单)|约定[^，,。；;\n]{0,20}交付"),
}
_FILLER = re.compile(
    r"请问|告诉我|帮我|找一下|关于|我们|我的|之前|现在|(?:最近|最新)(?:一次)?|到底|有没有|是不是|是否|"
    r"是怎样|是什么|在哪里|什么时候|什么|哪些|哪个|如何|怎么|怎样|多少|哪里|情况|进度|到了哪一步|了吗|了没|的|吗|呢|"
    r"\b(?:when|where|what|which|how|why|was|were|did|has|been|our|my|is|are|do|we)\b"
)
_MAX_CANDIDATES = 48
_MAX_WEAK = 4
_EXCERPT = 220


class _Hit(NamedTuple):
    matches_stage: bool
    relevance: float
    updated: str
    source: dict
    certainty: str | None
    proof: bool
    weak: bool
    links: tuple
    semantic_only: bool
    hybrid: float
    anchors: frozenset
    secondary: bool
    support: float
    omitted: bool = False
    leading: bool = False
    inventory: bool = False
    claim: str = ""
    counter_only: bool = False

    def order(self):
        return not self.weak, self.matches_stage, self.relevance + self.hybrid, self.updated, self.source["id"]


def _names(stage, clause):
    # 完成 in “测试完成” describes that test, not the implementation.
    if stage == "implemented" and _OTHER_STAGE.search(clause):
        return re.search(r"实现|交付|开发", clause)
    return re.search(_INTENT[stage], clause)


def _when(clause, clock=False):
    if clock:
        return routes._CLOCK_VALUE.search(ranking.normalize(clause))
    return routes._TIME_EVIDENCE.search(clause) or tools._DATE.search(clause)


def _outcome(clause):
    clause = re.sub(r"按(?:照)?(?:既定|原)?计划", "", clause)
    if project_evidence._NEGATIVE.search(clause) or _DENIAL.search(clause):
        return "negative"
    if _SCHEDULED.search(clause) or project_evidence._PENDING.search(clause):
        return "planned"
    if project_evidence._UNCERTAIN.search(clause):
        return "uncertain"
    if _RESULT.search(clause):
        return "actual"
    # A bare time attached to a milestone describes a slot, not a receipt.
    return "planned" if _when(clause) else ""


def _claim(stage, text, *, tagged=False):
    """A receipt can omit the milestone name, but cannot certify another one."""
    state = ""
    active = False
    implicit = tagged and not _OTHER_STAGE.search(text)
    for clause in _CLAUSES.split(text):
        if not clause.strip():
            continue
        if not implicit and not _names(stage, clause):
            active = active and not _OTHER_STAGE.search(clause)
            if active and _DENIAL.match(clause, _LINK.match(clause).end()):
                return "negative"
            continue
        active = True
        outcome = _outcome(clause)
        if outcome == "negative":
            return outcome
        if outcome == "actual" or not state:
            state = outcome
    if not state and not active and tagged:
        return "uncertain"
    return state


def _timed(stage, text, clock=False, outcome=None):
    return any(_names(stage, clause) and _when(clause, clock)
               and (not outcome or _outcome(clause) == outcome)
               for clause in _CLAUSES.split(text))


def _excerpt(text, words, chunk=None, *, negative=None, signals=routes.signals, references=None, supports=None):
    if len(text) <= _EXCERPT:
        return text
    # Exclude recurring boilerplate from the focus score, but quote a single
    # contiguous span of the original. Never glue different sentences together.
    sentences = list(re.finditer(r"[^。！？\n]+[。！？]?", text))
    counts = Counter(m.group().strip() for m in sentences)
    center = 300 * chunk + 150 if chunk is not None else 0
    letters = set("".join(words))

    def priority(piece):
        negated = bool(negative and negative.search(ranking.normalize(piece)))
        return negated, references(piece) if references else 0, bool(supports and supports(piece))

    def score(m):
        sentence = m.group().strip()
        middle = (m.start() + m.end()) // 2
        overlap = len(words & signals(sentence))
        distinct = counts[sentence] == 1
        return (priority(sentence), overlap > 0, distinct and len(sentence) >= 4, overlap,
                len(letters.intersection(sentence)), -abs(middle - center))

    if sentences:
        best = max(sentences, key=score)
        if best.end() - best.start() <= _EXCERPT:
            center = (best.start() + best.end()) // 2
        else:
            half = _EXCERPT // 2
            starts = range(best.start(), best.end(), half)
            center = max((min(i, best.end() - _EXCERPT) + half for i in starts),
                         key=lambda mid: (priority(text[mid-half:mid+half]),
                                          len(words & signals(text[mid-half:mid+half])),
                                          -abs(mid - center)))
    start = max(0, min(center - _EXCERPT // 2, len(text) - _EXCERPT))
    return text[start:start + _EXCERPT]


def _matches(rows, c, question, words, stage, plan, habit, policy, passages, mixed, *, signals, trace,
             linked=False, deployment="", category=None, timing=False):
    codes = {word for word in words if routes._CODE.fullmatch(word)}
    names = routes.named_terms(question, words)
    required = words if category else codes | names
    dates = routes.dates(question)
    partial_date = any(routes._MONTH_DAY.fullmatch(day) for day in dates)
    numbers = routes.identifiers(question)
    query = ranking.normalize(question)
    natural = bool(routes._QUESTION.search(query))
    constraints = routes.constraints(query)
    milestone_time = timing and stage in _MILESTONES
    clock = bool(routes._CLOCK_QUERY.search(query))
    negative = routes.negative_evidence(query)
    if milestone_time:
        other_constraints = routes.constraints(routes._TIME.sub(" ", routes._CLOCK_QUERY.sub(" ", query)))

    def references(piece):
        # Prefer the window containing the requested date/identifier over an
        # otherwise similar passage from another run of the same project.
        normalized = ranking.normalize(piece)
        return ((len(dates.intersection(routes.dates(normalized, evidence=True))) if dates else 0)
                + (len(numbers & routes.identifiers(normalized)) if numbers else 0)
                + (len(codes.intersection(routes._CODE.findall(normalized))) if codes else 0))

    def eligible(sentence):
        normalized = ranking.normalize(sentence)
        return (not numbers or numbers <= routes.identifiers(sentence)) and (
            not dates or dates <= routes.dates(normalized, evidence=True)
        ) and (not plan or _RELEASE_PLAN.search(sentence)) and (not habit or _ROUTINE.search(sentence))

    def timed(text):
        return (not constraints or constraints(text)) and _timed(stage, text, clock)

    def timed_or_denied(text):
        # A correction often omits the hour. It must still pass every other
        # condition, and is never a standalone answer to a timing question.
        return timed(text) or (not linked and (not other_constraints or other_constraints(text))
                               and _claim(stage, text, tagged=meta.get("stage") == stage) == "negative")

    def categorized(text):
        return _CATEGORY_TEXT[category].search(text) and (not constraints or constraints(text))

    for row, meta in rows:
        supports = constraints
        if milestone_time:
            supports = timed_or_denied
        elif category and not (category == "decision" and
                               (row["kind"] == "decision" or meta.get("stage") == "decided")):
            supports = categorized
        weight = policy.weight(row["id"])
        if not weight:
            continue
        if linked:
            trace.linked += 1
        else:
            trace.checked += 1
        if deployment and not linked and ranking.normalize(row["title"]) != deployment:
            trace.rejected["condition"] += 1
            continue
        if ask_safe.has_location(row["body"]):
            if deployment or linked or not c["private"] or row["scope"] != "private" or row["owner"] != c["user"]:
                trace.rejected["protected"] += 1
                continue
            excerpt = ask_safe.extract(
                row["body"], (row["title"], row["client"], *meta.values()),
                words, signals, timed if milestone_time else supports or bool, _EXCERPT, eligible,
            )
            if excerpt:
                # No title, dossier, vector, link or stage credit for a partial quote.
                source = dict(id=row["id"], revision=row["revision"], title=row["title"],
                              excerpt=excerpt, client=row["client"], scope=row["scope"],
                              kind=row["kind"], topic=meta.get("topic", ""),
                              branch=meta.get("branch", ""), stage="unknown")
                yield _Hit(False, 1., row["updated"], source, None, False, True, (),
                           False, 0., frozenset(words), False, 0., omitted=True)
            else:
                trace.rejected["protected"] += 1
            continue
        passage = passages.get(row["id"])
        native = mixed.get(row["id"])
        weak = linked
        semantic_only = False
        evidence = meta.get("evidence", "")
        if plan and not _RELEASE_PLAN.search(row["title"] + "\n" + row["body"]):
            trace.rejected["condition"] += 1
            continue
        if habit and row["kind"] != "preference" and not _ROUTINE.search(row["title"] + "\n" + row["body"]):
            trace.rejected["condition"] += 1
            continue
        content = "\n".join((row["title"], row["body"], evidence))
        if numbers and not numbers <= routes.identifiers(content + "\n" + meta.get("topic", "")):
            trace.rejected["condition"] += 1
            continue
        if dates and not dates <= routes.dates(content, evidence=True):
            trace.rejected["condition"] += 1
            continue
        if supports and not supports(content):
            trace.rejected["condition"] += 1
            continue
        relevance = 0.
        common = set()
        prefer_receipt = False
        if words:
            title = signals(row["title"])
            proof = signals(evidence)
            subject = signals(meta.get("topic", ""))
            body = signals(row["body"])
            common = title | proof | subject | body
            if not required <= common:
                trace.rejected["condition"] += 1
                continue
            strong = len(common) * 2 > len(words) and (len(words) == 1 or tools._supported(common))
            if not strong and not linked:
                # A pure vector lead is only useful for a substantive question,
                # never for a named stage, date, identifier or exact constraint.
                pure = not (stage or dates or numbers or habit or plan) and len(words) >= 3
                if not routes.weak_match(words, common, title, passage, natural, pure, native, named=bool(names)):
                    trace.rejected["coverage"] += 1
                    continue
                weak = True
                semantic_only = not common
            prefer_receipt = bool(proof and len(proof - title) >= len(body - title))
            relevance = (len(common) + .35 * len(proof) + .2 * len(title)) / len(words)
            if passage:
                relevance += .35 * policy.semantic * passage.score
            relevance += .08 * (weight - 1)
        if tools.sensitive("\n".join((row["title"], row["body"], row["client"],
                                     evidence, *tools.group(meta)))):
            trace.rejected["protected"] += 1
            continue
        actual = meta.get("stage", "unknown")
        if actual not in ("unknown", "proposed") and not evidence:
            actual = "unknown"
        # A status request may still return other milestones for review. They
        # cannot establish the requested stage even with high vector similarity.
        use_proof = bool(evidence and (prefer_receipt or actual == stage
                                       or (category == "decision" and actual == "decided")))
        chunk = passage.chunk if passage else native.chunk if native else None
        if negative and not negative.search(ranking.normalize(evidence)):
            use_proof = False
        # Never splice evidence and body. If the preferred field misses a
        # constraint, try the other current field and label it correctly.
        fields = (use_proof, not use_proof) if evidence else (False,)
        inventory = False
        literal = ""
        if deployment and linked:
            record = routes.deployment_record(deployment, row["title"], row["body"], meta)
            if not record or len(record[2]) > _EXCERPT:
                trace.rejected["evidence"] += 1
                continue
            role, proof, literal = record
            inventory = role == "index"
            fields = (proof,)
        for use_proof in fields:
            excerpt = literal or _excerpt(evidence if use_proof else row["body"], words,
                               None if use_proof else chunk, negative=negative, signals=signals,
                               references=references if codes or dates or numbers else None, supports=supports)
            if routes.different_codes(excerpt, codes):
                continue
            quoted = ranking.normalize(row["title"] + "\n" + excerpt)
            if supports and not supports(excerpt if milestone_time else quoted):
                continue
            if dates:
                quoted_dates = routes.dates(quoted, evidence=True)
                if not dates <= quoted_dates:
                    continue
                # A date in the heading cannot turn a differently dated
                # receipt into evidence for the requested day.
                if use_proof and routes.different_days(excerpt, dates):
                    continue
            if required and not required <= signals(quoted + " " + meta.get("topic", "")):
                continue
            if numbers and not numbers <= routes.identifiers(quoted + " " + meta.get("topic", "")):
                continue
            break
        else:
            trace.rejected["evidence"] += 1
            continue
        # A matching body cannot verify a milestone whose own receipt
        # failed the query constraints (for instance a different run ID).
        certainty = meta.get("certainty")
        if not use_proof and evidence and (
            stage == actual or routes.different_codes(evidence, codes)
            or (dates and routes.different_days(evidence, dates))
        ):
            actual, certainty, weak = "unknown", None, True
        if partial_date:
            # The year must not be inferred from a month and day.
            weak = True
        milestone = stage if stage in _MILESTONES else actual
        claim = _claim(milestone, excerpt, tagged=actual == milestone) if milestone in _MILESTONES else ""
        if actual in _MILESTONES:
            # A confirmed field can itself be a plan. Check the full receipt
            # before accepting a cropped passage, and respect explicit denials.
            receipt = claim if actual == milestone and excerpt == evidence else _claim(actual, evidence, tagged=True)
            body = receipt if row["body"] == evidence else _claim(actual, row["body"], tagged=True)
            if ("negative" in (body, receipt) and body != receipt and
                    not _same_event(_event(actual, evidence), _event(actual, row["body"]))):
                body = ""
            if {body, receipt} == {"actual", "negative"}:
                receipt = "conflict"
            elif body == "negative" or (not receipt and body == "planned"):
                receipt = body
            # A completed milestone in another clause does not establish the
            # hour of completion. The only clock may belong to its earlier plan.
            if (milestone_time and actual == stage and receipt == "actual"
                    and not _timed(stage, excerpt, clock, outcome="actual")):
                receipt = "uncertain"
            if not receipt and stage == actual:
                receipt = "uncertain"
            if receipt and receipt != "actual":
                if actual == milestone:
                    claim = receipt
                actual, certainty = "unknown", None
        source = dict(id=row["id"], revision=row["revision"], title=row["title"],
                      excerpt=excerpt,
                      client=row["client"], scope=row["scope"], kind=row["kind"],
                      topic=meta.get("topic", ""), branch=meta.get("branch", ""), stage=actual)
        links = ()
        if c["private"] and row["scope"] == "private" and row["owner"] == c["user"]:
            links = tuple(json.loads(row["related"] or "[]"))
        support = passage.score if passage else native.similarity if native else 0.
        secondary = weak and not linked and native and len(common) == 1 and support < .53
        yield _Hit(actual == stage, relevance, row["updated"], source, certainty,
                   use_proof, weak, links, semantic_only, native.bonus * policy.semantic if native else 0.,
                   frozenset(common), bool(secondary), support,
                   leading=bool(native and native.position < 3), inventory=inventory, claim=claim,
                   counter_only=bool(milestone_time and not timed(excerpt)
                                     and not (claim == "conflict" and timed(row["body"]))))


def _diverse(hits, limit):
    """Keep independent excerpts early, deferring repeated headings and clients."""
    chosen, pending = [], list(hits)
    while pending and len(chosen) < limit:
        def priority(hit):
            source = hit.source
            title = any(h.source["title"] == source["title"] for h in chosen)
            client = any(h.source["client"] == source["client"] for h in chosen)
            repeated = any(h.source["excerpt"] == source["excerpt"]
                           and h.source["stage"] == source["stage"] for h in chosen)
            return (not hit.secondary, hit.matches_stage, not repeated,
                    hit.relevance + hit.hybrid - .22 * title - .05 * client)
        best = max(pending, key=priority)
        chosen.append(best)
        pending.remove(best)
    return chosen


def _event(stage, text, heading="", topic=""):
    """Compare only the named milestone. Missing detail is not disagreement."""
    text = ranking.normalize(text)
    clause = next((part for part in _CLAUSES.split(text) if _names(stage, part)), text)
    prefix = clause[:match.start()] if (match := _names(stage, clause)) else ""
    prefix = prefix.removeprefix(ranking.normalize(topic))
    prefix = routes._TIME_EVIDENCE.sub(" ", tools._DATE.sub(" ", _PHASE.sub(" ", prefix)))
    prefix = _SCHEDULED.sub(" ", routes._CODE.sub(" ", prefix))
    prefix = re.sub(r"项目|已经|没有|已|未|没|于|原定|后来|随后|按计划|实际|现已|通过|完成|在|每|的|将|定|按", " ", prefix)
    # Retrieval tokens omit single characters. Here 甲 and 乙 may name two
    # different objects even when both receipts have exactly the same hour.
    subject = set(re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", prefix))
    heading = ranking.normalize(heading)
    phase = _PHASE.findall(clause) or _PHASE.findall(heading)
    codes = routes._CODE.findall(clause) or routes._CODE.findall(heading)
    day = _DAY.search(clause)
    date = {d for d in routes.dates(clause) if routes._FULL_DAY.fullmatch(d)}
    return (set(phase), set(codes), date, {day[1] or day[0]} if day else set(), subject)


def _same_event(a, b):
    return all(not x or not y or x & y for x, y in zip(a, b))


def _milestone_hits(pool, stage, limit, latest, *, final):
    """Reserve opposing evidence before either the candidate or display cut."""
    def order(hit):
        if latest:
            return not hit.weak, hit.matches_stage or bool(hit.claim), hit.updated, hit.source["id"]
        return hit.order()

    ranked = sorted(pool, key=order, reverse=True)
    direct = [h for h in ranked if not h.counter_only]
    if latest and final:
        direct = direct[:1]
    denials = [h for h in ranked if not h.weak and h.claim == "negative"]
    positive = [h for h in ranked if not h.weak and h.claim in ("actual", "planned")]
    events = {}

    def event(hit):
        src = hit.source
        uid = src["id"]
        if uid not in events:
            events[uid] = _event(stage, src["excerpt"], src["title"], src["topic"])
        return events[uid]

    def matches(a, b):
        return tools.group(a.source) == tools.group(b.source) and _same_event(event(a), event(b))

    paired = {}
    for hit in direct:
        if hit.weak or hit.source["id"] in paired:
            continue
        if hit.claim == "negative":
            other = next((h for h in positive if matches(hit, h)), None)
        elif hit.claim in ("actual", "planned"):
            other = next((h for h in denials if matches(hit, h)), None)
        else:
            continue
        if other:
            for h in (hit, other) if hit.claim == "negative" else (other, hit):
                paired[h.source["id"]] = h
    if not final:
        # Keep a counterexample available if its timed peer arrives later.
        keep = {}
        for h in direct[:1] + denials[:1] + positive[:1] + list(paired.values()) + ranked:
            keep.setdefault(h.source["id"], h)
        return list(keep.values())[:limit]
    checked = [h._replace(claim="conflict", matches_stage=True, certainty=None,
                          source=dict(h.source, stage="unknown")) for h in paired.values()]
    return (checked + [h for h in direct if h.source["id"] not in paired])[:limit]


def _unique(hits, limit, trace, *, milestone=None, latest=False):
    """Collapse identical citations before the cap so one copied note cannot crowd out other facts."""
    pool = {}
    for hit in hits:
        item = hit.source
        # A distinct heading or edge on a graph node may be needed to prove a path.
        if hit.links or item["scope"] == "shared":
            citation = (tools.comparable(item["title"]), tools.comparable(item["excerpt"]))
        else:
            citation = routes.citation_key(item["title"], item["excerpt"])
        key = (tools.group(item), item["stage"], citation, hit.proof, hit.certainty, hit.claim,
               item["kind"], item["scope"])
        other = pool.get(key)
        if other:
            trace.duplicates += 1
            if hit.order() <= other.order():
                continue
        pool[key] = hit
        if len(pool) > 2 * limit:
            if milestone:
                keep = _milestone_hits(pool.values(), milestone, limit, latest, final=False)
                ids = {h.source["id"] for h in keep}
                pool = {k: h for k, h in pool.items() if h.source["id"] in ids}
            else:
                pool = dict(nlargest(limit, pool.items(), key=lambda pair: pair[1].order()))
    if milestone:
        return _milestone_hits(pool.values(), milestone, limit, latest, final=True)
    return nlargest(limit, pool.values(), key=_Hit.order)


def _select(hits, limit, trace):
    strong = [hit for hit in hits if not hit.weak]
    direct = [h for h in strong if h.claim == "conflict"][:limit]
    direct += _diverse([h for h in strong if h.claim != "conflict"], limit - len(direct))
    # Only show weak leads in the same topic/branch as the primary result.
    group = tools.group(hits[0].source)
    seen = {tools.comparable(hit.source["excerpt"]) for hit in direct}
    weak = []
    anchors = set().union(*(h.anchors for h in direct))
    for hit in sorted(hits, key=lambda h: h.secondary):
        if not hit.weak or tools.group(hit.source) != group:
            continue
        if hit.secondary and not (anchors & hit.anchors):
            continue
        if hit.semantic_only and (direct or weak):
            # A leading native hit can supplement an accepted lexical match.
            # Lower-ranked vector-only matches still need stronger similarity.
            if hit.support < (.63 if hit.leading else .65):
                continue
        excerpt = tools.comparable(hit.source["excerpt"])
        if excerpt not in seen:
            weak.append(hit)
            if not hit.secondary:
                anchors.update(hit.anchors)
            seen.add(excerpt)
        else:
            trace.duplicates += 1
    return direct + _diverse(weak, min(_MAX_WEAK, limit - len(direct)))


def _empty(steps, message="没有找到足够相关的可引用记录。"):
    return dict(answer=message, sources=[], steps=steps, needs_review=True)


def _expand(db, c, allowed, screen, hits, limit, trace, *, deployment=""):
    """Walk only current private links. An index is emitted with its service or not at all."""
    seen = {h.source["id"] for h in hits}
    quoted = {tools.comparable(h.source["excerpt"]) for h in hits}
    first_group = tools.group(hits[0].source)
    frontier = [(h,) for h in hits[:3] if not h.weak and h.source["scope"] == "private"
                and tools.group(h.source) == first_group]
    selected = set(seen)
    for depth in (1, 2):
        if not frontier or len(hits) >= limit:
            break
        # A weak first-hop match may already occupy a slot in the original
        # shortlist. Reuse that citation instead of duplicating or skipping it.
        following = []
        if depth == 1 and not deployment:
            for hit in hits:
                if hit.weak and len(following) < 3:
                    parent = next((path for path in frontier if routes.direction(path[-1], hit)), None)
                    if parent:
                        following.append((*parent, hit))
        ids = [uid for uid in routes.linked_ids(db, c, [p[-1] for p in frontier]) if uid not in seen]
        if not ids and not following:
            break
        seen.update(ids)
        rows = ((row, meta) for row, meta in routes.rows(db, allowed, (), ids, only_ids=True)
                if row["scope"] == "private" and row["owner"] == c["user"]
                and (meta.get("topic", ""), meta.get("branch", "")) == first_group)
        linked = sorted(screen(rows, linked=True), key=_Hit.order, reverse=True)
        added = 0
        for hit in linked:
            parent = next((path for path in frontier if routes.direction(path[-1], hit)), None)
            if parent is None:
                # A legacy extension may only supply IDs. Keep a one-hop lead
                # when its heading is present in a returned quotation. It
                # cannot prove an arrow or carry a second hop.
                if (deployment or depth > 1 or not any(
                    hit.source["title"] in path[-1].source["excerpt"] for path in frontier
                )):
                    continue
            path = (*parent, hit) if parent else (hit,)
            if hit.inventory:
                # Do not spend a citation on a directory with no verified endpoint.
                if depth == 1 and len(following) < 3 and len(hits) + 2 <= limit:
                    following.append(path)
                continue
            new = [h for h in path if h.source["id"] not in selected]
            if len(hits) + len(new) > limit:
                continue
            excerpts = {tools.comparable(h.source["excerpt"]) for h in new}
            if len(excerpts) < len(new) or excerpts & quoted:
                trace.duplicates += 1
                continue
            hits.extend(new)
            selected.update(h.source["id"] for h in new)
            quoted.update(excerpts)
            added += 1
            if parent and not deployment and len(following) < 3:
                following.append(path)
            if added >= 3 or len(hits) >= limit:
                break
        frontier = following


def collect(store, c, p: Request):
    if c["access"] not in ("read", "write", "studio") or (p.topic and not c["private"]):
        raise PermissionError("缺少查询该范围的权限")
    if any(tools.sensitive(value) for value in (p.query, p.topic, p.branch) if value):
        raise ValueError("请移除敏感信息后重试")
    trace = Trace()
    # Only the older starter templates unambiguously prepend the topic.
    # In a typed question the same text can be the attribute or action itself
    # (预算是多少？ / 验收通过了吗？). Keep that question for all filters.
    question = p.query
    topic = ranking.normalize(p.topic)
    query = ranking.normalize(question)
    tail = query if _CATEGORY.fullmatch(query) else query.removeprefix(topic).strip()
    if topic and query != tail and _CATEGORY.fullmatch(tail):
        question = tail
        query = tail
    window = routes.requested_window(query)
    focus = query if any(re.fullmatch(pattern, topic) for pattern in _INTENT.values()) else tail
    starter = _CATEGORY.search(focus)
    category = starter.lastgroup if starter else None
    if starter:
        focus = focus[:starter.start()]
    focus, plan = _RELEASE_PLAN.subn(" ", focus)
    focus, habit = _HABIT.subn(" ", focus)
    # In 完成验收 / 验收已完成 the verb modifies the named milestone.
    focus = re.sub(r"完成(?=验收|测试|上线|发布)|(?<=验收|测试|上线|发布)(?:是否)?(?:已经?)?完成", "", focus)
    intents = [key for key, pattern in _INTENT.items() if re.search(pattern, focus)]
    stage = intents[0] if intents else None
    timing = bool(stage and (routes._TIME.search(focus) or routes._CLOCK_QUERY.search(focus)
                             or re.search(r"时间|排期", focus)))
    for pattern in _INTENT.values():
        focus = re.sub(pattern, " ", focus)
    if timing:
        # Keep the subject as the search anchor. The original query still
        # supplies exact date, time and identifier constraints.
        focus = routes._TIME.sub(" ", routes._CLOCK_QUERY.sub(" ", focus))
        focus = re.sub(r"时间|排期|实际", " ", focus)
    focus = routes.reformulate(_FILLER.sub(" ", focus))
    deployment = routes.deployment_host(query) if p.depth == "explore" else ""
    if deployment:
        focus = deployment
    words = routes.signals(focus)
    steps = ["核对查询范围 · 问题缺少可检索的主题或关键词，本次未检索，返回 0 条"]
    overview = p.topic and (category or stage or re.search("进展|进度|状态", query)
                            or not tail or (query != tail and routes.constraints(query)))
    if not words and not overview and not plan:
        return _empty(steps, "请先选择项目或在问题中补充主题和关键词。")
    # For a pure stage/overview request keep newest-first order. A vector
    # match to an older statement must not eclipse a newer release statement.
    latest = bool(re.search(r"(?:最近|最新)一次", query) or (category == "scope" and "上次" in query))
    mode = p.depth
    if mode == "auto":
        mode = "deep" if len(words) >= 6 or len(intents) > 1 else "smart"
    steps = [trace.routing(p, mode, len(words))]
    if window:
        steps[0] += " · " + window.label()
        if window.start >= window.stop:
            steps[0] += "，本次未检索，返回 0 条"
            return _empty(steps, window.label() + "。")
    vectors = []
    if store.encoder and words and mode != "fast":
        vectors.append(store.encoder.encode(question))
        if mode in ("deep", "explore") and focus and focus != query:
            vectors.append(store.encoder.encode(focus))

    with store.search_gate, store.db() as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        policy = routes.policy(db, c)
        allowed = routes.permissions(db, c, p, policy)
        if window:
            allowed = window.scope(allowed)
        if not policy.semantic:
            vectors = []
        trace.vectors = len(vectors)
        passages = routes.semantic(db, store, allowed, vectors, policy, 96 if len(vectors) > 1 else 48)
        mixed = routes.mixed(db, store, allowed, question, vectors, policy, _MAX_CANDIDATES)
        anchors = {"上线", "发布"} if plan and not words else words
        rows = routes.rows(db, allowed, anchors, passages.keys() | mixed.keys(), topic=bool(p.topic))
        screen = partial(_matches, c=c, question=question, words=words, stage=stage, plan=plan,
                         habit=habit, policy=policy, passages=passages, mixed=mixed,
                         signals=routes.probes(store, words, routes.signals), trace=trace,
                         deployment=deployment, category=category, timing=timing)
        groups = set()
        weak_groups = set()

        def candidates():
            for hit in screen(rows):
                source = hit.source
                if hit.counter_only and not milestone:
                    continue
                if source["topic"] and not hit.counter_only:
                    target = weak_groups if hit.weak else groups
                    target.add((source["topic"], source["branch"]))
                    if len(groups) > 1:
                        trace.stopped = True
                        return
                yield hit

        milestone = stage if len(intents) == 1 and stage in _MILESTONES else None
        if latest and not milestone:
            hits = nlargest(1, candidates(), key=lambda h: (not h.weak, h.matches_stage, h.updated, h.source["id"]))
        else:
            hits = _unique(candidates(), _MAX_CANDIDATES, trace, milestone=milestone, latest=latest)
        trace.search_time = trace.checkpoint()
        if len(groups) > 1 or (hits and hits[0].weak and len(weak_groups) > 1):
            return trace.finish(_empty(steps, "命中不同主题或分支，请指定主题和分支后再查询。"), reason="需先明确主题或分支")
        if not hits:
            return trace.finish(_empty(steps), reason="没有可引用的依据")
        if deployment and (len(hits) != 1 or hits[0].weak):
            return trace.finish(_empty(steps, "需要能唯一定位的服务器记录。"), reason="服务器记录不明确")
        if (len(hits) > 1 and hits[0].semantic_only and hits[1].semantic_only
                and abs(hits[0].relevance - hits[1].relevance) < .015):
            return trace.finish(_empty(steps, "多个线索都缺少直接依据，请补充对象或关键词。"), reason="多条语义线索接近")
        selected = _select(hits, p.limit, trace)
        if not selected:
            return trace.finish(_empty(steps), reason="线索不足，需补充条件")
        if mode == "explore" and not hits[0].weak and not latest:
            bound = min(p.limit, sum(not h.weak for h in selected) + _MAX_WEAK)
            _expand(db, c, allowed, screen, selected, bound, trace, deployment=deployment)
            trace.paths = routes.citation_paths(selected)
        if deployment and not trace.paths:
            return trace.finish(_empty(steps, "本次未找到可完整引用的服务部署路径。"), reason="缺少完整路径或引用名额")
    result = _answer(hits, selected, steps, intents, plan, timing)
    if trace.paths:
        result["answer"] += "\n显式关联路径 " + "、".join(trace.paths) + "。箭头表示记录中的关联方向。"
        if deployment:
            result["answer"] += "运行情况仅按引用原句列出，当前状态仍需核实。"
    return trace.finish(result, selected)


def _schedule_quotes(selected, stage):
    """Only cite direct, visible passages with a milestone and time in the same clause."""
    for i, hit in enumerate(selected, 1):
        text = hit.source["excerpt"]
        if hit.weak or hit.omitted or hit.claim != "planned" or _UNSET.search(text):
            continue
        for sentence in re.split(r"[。！？；;\n]", text):
            if _timed(stage, sentence, outcome="planned"):
                yield i, sentence.strip()


def _answer(hits, selected, steps, intents, plan, timing=False):
    lines = []
    first = hits[0].source
    review = any(h.source["title"] == first["title"] and h.source["excerpt"] != first["excerpt"]
                 and h.source["stage"] == first["stage"] for h in hits[1:])
    if review:
        lines.append("同题记录内容有差异，请核对来源和版本。")
    available = {hit.source["stage"] for hit in hits if not hit.weak}
    shown = {hit.source["stage"] for hit in selected if not hit.weak}
    missing = [_STAGE[key] for key in intents if key not in available]
    skipped = [_STAGE[key] for key in intents if key in available and key not in shown]
    # A timetable can answer a timing question, never certify an outcome.
    stage = intents[0] if len(intents) == 1 else None
    conflict = any(h.claim == "conflict" and not h.weak for h in hits)
    if conflict:
        lines.append("同一阶段的记录存在矛盾，无法确认完成情况，请核对原文。")
        review = True
    schedule = list(_schedule_quotes(selected, stage)) if missing and stage in _MILESTONES and not conflict else []
    quoted = None
    if schedule:
        name = _STAGE[stage].removesuffix("记录")
        if len(schedule) == 1 and not review:
            index, sentence = schedule[0]
            when = f"{name}排期原文「{sentence}」[{index}]。"
            source = selected[index - 1]
            if source.source["excerpt"] == sentence and not source.certainty:
                quoted = index
        else:
            refs = "、".join(dict.fromkeys(f"[{i}]" for i, _ in schedule))
            when = f"请核对{name}排期 {refs}。"
        status = f"当前引用无法确认已{'实现' if stage == 'implemented' else '完成' + name}。"
        lines.append(when + status if timing else status + when)
        review = True
    elif missing and stage in _MILESTONES and any(h.claim == "negative" and not h.weak for h in selected):
        lines.append("记录中有否定或变更，无法确认完成情况，请核对原文。")
        review = True
    elif missing and not conflict:
        lines.append(f"未找到对应的{'、'.join(missing)}，以下原文仅供核对。")
        review = True
    if skipped:
        lines.append(f"本次引用未覆盖{'、'.join(skipped)}，请单独查询核对。")
        review = True
    if plan:
        lines.append("以下为计划原文，执行情况需另行核实。")
        review = True
    for i, hit in enumerate(selected, 1):
        src, certainty = hit.source, hit.certainty
        label = _STAGE[src["stage"]] if src["topic"] else "记忆"
        if hit.claim == "conflict":
            label = "阶段待核对"
        elif certainty and hit.claim in ("", "actual"):
            label += "（本人确认）" if certainty == "confirmed" else "（自述）"
        if src["stage"] == "proposed" or certainty == "reported" or hit.claim not in ("", "actual"):
            review = True
        if i == quoted:
            continue
        if hit.weak:
            label = "待核对线索 · " + label
            review = True
        if hit.omitted:
            label += " · 仅限本地，已省略含路径或网址的内容"
        field = "证据" if hit.proof else "原文"
        lines.append(f'[{i}] {label} · {field}「{src["excerpt"]}」')
    return dict(answer="\n".join(lines), sources=[hit.source for hit in selected],
                steps=steps, needs_review=review)

"""Local milestone evidence. A field names a stage but cannot supply its predicate."""
import re
from typing import NamedTuple

import agent_tools as tools
import ask_routes as routes
import project_evidence
import ranking


_ACTION = {
    "accepted": re.compile(r"验收"),
    "released": re.compile(r"发布|上线|\b(?:released?|deployed)\b"),
    "deployment": re.compile(r"部署|投产"),
    "tested": re.compile(r"测试|验证|回归|\btest(?:ed)?\b"),
    "implemented": re.compile(r"实现|交付|开发"),
}
_SCHEDULED = re.compile(r"排期|安排|定于|定在|改到|改为|改至|暂定|预计|计划|每(?:周|星期|月|天|日)|"
                        r"将于|拟于|预定|原定|准备|打算|即将|将要|将会|(?:拟|将|待)(?:在|完成|通过|验收|测试|上线|发布)|"
                        r"明(?:天|日|早|晚|年)|后天|下(?:个)?(?:周|星期|礼拜|月|季度)")
_DENIAL = re.compile(r"(?:没(?:有)?|未)(?:能|过|验收|完成|通过|上线|发布|测试|交付|实现)|不(?:合格|予通过|通过|达标)|"
                     r"暂缓|延期|推迟|改期|取消|作废|撤回|撤销|驳回|拒绝|失败|回滚")
_OTHER_STAGE = re.compile(r"验收|测试|验证|回归|发布|上线|实现|开发|部署|投产|交付")
_CLAUSES = re.compile(r"[,，。;；!！\n]|(?:但是|但|然而|不过|而)(?=[^，。；\n]{0,12}(?:验收|测试|验证|发布|上线|交付|实现))")
_PHASE = re.compile(r"第?([\d〇零一二三四五六七八九十百两]+(?:期|轮|批|阶段|版))")
_VERSION = re.compile(r"(?<![a-z0-9_])v\d+(?:\.\d+)*(?![a-z0-9_])")
_DAY = re.compile(r"(?:周|星期|礼拜)([一二三四五六日天])|(?:昨|今|明|后)天")
_LINK = re.compile(r"(?:随后|稍后|后来|后续|现在|目前|实际|结果|最终|结论|原定|已经|依然|仍然|本次|排期|计划|"
                   r"[该此现已又被也仍后但却再并才还的\s])*")


def _when(clause, clock=False):
    if clock:
        return routes._CLOCK_VALUE.search(ranking.normalize(clause))
    return routes._TIME_EVIDENCE.search(clause) or tools._DATE.search(clause)


def _identity(stage, clause, heading="", topic=""):
    """Compare only the named milestone. Missing detail is not disagreement."""
    prefix = clause[:match.start()] if (match := _ACTION[stage].search(clause)) else ""
    prefix = _VERSION.sub(" ", prefix.strip().removeprefix(ranking.normalize(topic)))
    prefix = routes._TIME_EVIDENCE.sub(" ", tools._DATE.sub(" ", _PHASE.sub(" ", prefix)))
    prefix = _SCHEDULED.sub(" ", routes._CODE.sub(" ", prefix))
    prefix = re.sub(r"项目|已经|没有|已|未|没|于|原定|后来|随后|按计划|实际|现已|通过|完成|在|每|的|将|定|按", " ", prefix)
    # Retrieval tokens omit single characters. Here 甲 and 乙 may name two
    # different objects even when both receipts have exactly the same hour.
    # Removing a particle can split one name into several spans. Compare
    # the complete ordered subject, not any shared word such as the action.
    prefix = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", prefix)
    parts = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", prefix)
    subject = {tuple(parts)} if parts else set()
    heading = ranking.normalize(heading)
    phase = _PHASE.findall(clause) or _PHASE.findall(heading)
    versions = _VERSION.findall(clause) or _VERSION.findall(heading)
    codes = routes._CODE.findall(clause) or routes._CODE.findall(heading)
    day = _DAY.search(clause)
    date = {d for d in routes.dates(clause) if routes._FULL_DAY.fullmatch(d)}
    return (set(phase), set(codes), set(versions), date, {day[1] or day[0]} if day else set(), subject)


def _event(stage, text, heading="", topic=""):
    fact = _pick(stage, text)
    return _identity(stage, fact.clause or ranking.normalize(text), heading, topic)


def _same_event(a, b):
    return all(not x or not y or x & y for x, y in zip(a, b))


# Predicates attach in either direction, e.g. 验收已通过 and 已通过验收.
# Only grammatical modifiers may intervene. In particular, a noun following
# the activity changes the object of 完成, whatever that noun happens to be.
_TIME = re.compile(r"(?:于|在)?(?:" + tools._DATE.pattern + "|" + routes._CLOCK_VALUE.pattern
                   + "|" + routes._TIME_EVIDENCE.pattern + ")")
_ASPECT = r"(?:已经?|正式|顺利){0,2}"
_DONE = re.compile(r":?" + _ASPECT + r"(?:完成|成功)了?")
_PASS = re.compile(r"(?:(?:结果|结论)(?:为|是)?)?:?" + _ASPECT + r"(?:通过|合格)了?")
_FINISHED = re.compile(r"(?:已经?(?:正式)?|完成了?|成功)$")
_REFERENCE = re.compile(r"回执:?" + routes._CODE.pattern)
_SLOT = re.compile(r"(?:时间|日期|排期)?(?:安排|定|改)?(?:于|在|到|为|至|:)?")
_AS_PLANNED = re.compile(r"按(?:照)?(?:既定|原)?计划")


class _Observation(NamedTuple):
    clause: str
    outcome: str


def _outcome(stage, clause, action):
    """Recognise one predicate with a named argument, never a bag of cues."""
    left, right = clause[:action.start()], clause[action.end():]
    before = _TIME.sub("", _AS_PLANNED.sub("", left.replace(" ", "")))
    after = _TIME.sub("", _AS_PLANNED.sub("", right.replace(" ", ""))).rstrip(".")
    bare = after in ("", "了")
    can_pass = stage in ("tested", "accepted")
    completed = (_DONE.fullmatch(after) or (can_pass and _PASS.fullmatch(after))
                 or (bare and (_FINISHED.search(before) or (can_pass and before.endswith(("通过", "通过了"))))))
    denied = _DENIAL.match(after, _LINK.match(after).end())
    # A schedule also needs the action itself as its object. No result
    # attached to a different noun can turn its date into a milestone slot.
    slot = bare or _SLOT.fullmatch(after)
    reference = _REFERENCE.fullmatch(after)
    if not (completed or denied or slot or reference):
        return ""
    context = _AS_PLANNED.sub("", clause)
    if denied or project_evidence._NEGATIVE.search(context) or _DENIAL.search(context):
        return "negative"
    if _SCHEDULED.search(context) or project_evidence._PENDING.search(context):
        return "planned"
    if project_evidence._UNCERTAIN.search(context):
        return "uncertain"
    if completed:
        return "actual"
    if reference:
        return "reference"
    return "planned" if slot and _when(clause) else ""


def _observations(stage, text):
    active = ""
    for part in _CLAUSES.split(ranking.normalize(text)):
        clause = part.strip()
        if not clause:
            continue
        action = _ACTION[stage].search(clause)
        if not action:
            # A retraction may use the preceding action as its antecedent.
            # An omitted action can never establish a positive result.
            if active and not _OTHER_STAGE.search(clause) and _DENIAL.match(clause, _LINK.match(clause).end()):
                yield _Observation(active, "negative")
            active = ""
            continue
        outcome = _outcome(stage, clause, action)
        active = clause if outcome else ""
        yield _Observation(clause, outcome)


_PRIORITY = {"": 0, "uncertain": 1, "reference": 2, "planned": 3, "actual": 4, "negative": 5}
_NONE = _Observation("", "")


def _pick(stage, text, target=None, topic="", clock=None):
    """Resolve only after binding each predicate to its own subject and time."""
    candidates = _observations(stage, text)
    if target and any(target):
        candidates = (item for item in candidates
                      if _same_event(target, _identity(stage, item.clause, topic=topic)))

    def order(item):
        return _PRIORITY[item.outcome], clock is not None and bool(_when(item.clause, clock))

    return max(candidates, key=order, default=_NONE)


def _claim(stage, text, *, tagged=False):
    return _pick(stage, text).outcome or ("uncertain" if tagged else "")


def _timed(stage, text, clock=False, outcome=None):
    return any(_when(part, clock) and (not outcome or kind == outcome)
               for part, kind in _observations(stage, text))


def assess(requested, actual, certainty, excerpt, evidence, body, *, subject="", topic="", timing=False, clock=False):
    """Check the visible quote against the complete receipt and any correction."""
    focus = requested or actual
    if focus not in _ACTION:
        return actual, certainty, ""
    target = None
    if requested:
        subject = routes._TIME.sub(" ", routes._CLOCK_QUERY.sub(" ", subject))
        target = _identity(requested, subject, topic=topic)
    visible = _pick(focus, excerpt, target, topic, clock if timing else None)
    if actual not in _ACTION:
        return actual, None if actual == "unknown" else certainty, visible.outcome

    if actual != focus:
        target = None
    proof = visible if actual == focus and excerpt == evidence else _pick(actual, evidence, target, topic)
    original = proof if body == evidence else _pick(actual, body, target, topic)
    receipt = proof.outcome
    # An identified release receipt may be backed by a deployment result.
    # A deployment plan on its own cannot attest a release.
    action = actual
    if receipt == "reference" and actual == "released" and not original.outcome:
        action = "deployment"
        original = _pick(action, body, target, topic)
    if original != proof and not _same_event(_identity(actual, proof.clause, topic=topic),
                                             _identity(action, original.clause, topic=topic)):
        original = _NONE
    if {original.outcome, receipt} == {"actual", "negative"}:
        receipt = "conflict"
    elif original.outcome == "negative" or (not receipt and original.outcome == "planned"):
        receipt = original.outcome
    elif receipt == "reference":
        # A reference alone is not a result. Its corresponding body must
        # explicitly attest the same action.
        receipt = "actual" if original.outcome == "actual" and excerpt == evidence else "uncertain"
    elif not receipt and actual != requested and excerpt == body:
        receipt = original.outcome

    if actual == focus and receipt == "actual":
        # Never use a completion outside the quoted span or borrow a clock
        # from another clause (e.g. an earlier plan).
        if visible.outcome not in ("actual", "reference") or (
                timing and (visible.outcome != "actual" or not _when(visible.clause, clock))):
            receipt = "uncertain"
    if not receipt and (requested or certainty == "confirmed"):
        receipt = "uncertain"
    claim = receipt if actual == focus else visible.outcome
    if receipt and receipt != "actual":
        return "unknown", None, claim
    return actual, certainty, claim

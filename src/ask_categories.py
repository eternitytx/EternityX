"""Local, extractive category evidence. A retrieval lead never certifies a state."""

from dataclasses import dataclass
import re

import project_activity as activity
import project_evidence as evidence
import ranking


# Keep a selected topic out of the constraints of a prefixed Studio starter.
STARTER = re.compile(
    r"(?:(?:还有|有)?哪些(?P<todo>待办)(?:事项)?|(?:最近|最新)?有哪些(?P<decision>决定|决策)|"
    r"(?:上次)?(?:约定的)?(?P<scope>交付范围)是什么)\s*[?？]?$"
)
DIRECT = {
    "decision": re.compile(r"(?<!未)(?<!没有)(?:决定|决策)(?![?？])|敲定|确定采用"),
    "scope": re.compile(r"交付的?(?:范围|内容|清单)|约定[^，,。；;\n]{0,20}交付"),
}


def question_text(query, topic):
    text = ranking.normalize(query)
    tail = text if STARTER.fullmatch(text) else text.removeprefix(ranking.normalize(topic)).strip()
    if topic and text != tail and STARTER.fullmatch(tail):
        return tail, tail
    return query, tail


# Read whole statements before choosing a quote. In particular a suffix in
# parentheses and a following "已完成" must not be cropped away.
_STATEMENT = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_CHECKED = re.compile(r"(?:^\s*[-*]?\s*\[[xX]\]|[☑✓✔]|[（(【\[]\s*已[^）)】\]]{1,12}[）)】\]])")
_UNCHECKED = re.compile(r"^\s*[-*]?\s*(?:\[ \]|☐)\s*")
_OPEN = activity._OPEN["todos"]


def _closed(text):
    return (activity._NO_OPEN.search(text) or activity._CLOSED["todos"].search(text)
            or activity._DONE.search(text) or _CHECKED.search(text)
            or evidence._NEGATIVE.search(text))


def _subject(text):
    # The project activity vocabulary matches 还需 in 还需要.
    value = activity._subject(_UNCHECKED.sub("", text), "todos")
    return ranking.normalize(value.removeprefix("要") if _OPEN.match(text) else value)


@dataclass(frozen=True)
class Work:
    quote: str = ""
    proof: bool = False
    subject: str = ""
    closed: tuple = ()
    counter: bool = False


def work(row, meta, *, semantic=False, supports=None, max_chars=220):
    """Return a single contiguous lead and literal closure keys, never a new fact.

    An unqualified later status makes the preceding item ambiguous. A new
    obligation after a completed statement can stand on its own. Treat a
    receipt as context even when only the body would fit a display window.
    """
    title = row["title"]
    pending = []
    closed = set()
    counter = False
    for proof, field in ((False, row["body"]), (True, meta.get("evidence", ""))):
        for match in _STATEMENT.finditer(field):
            sentence = match[0].strip()
            if not sentence:
                continue
            if _closed(sentence):
                counter = True
                status = re.sub(r"已?(?:撤销|撤回|作废)", "已取消", sentence)
                for category, subject in activity._closure(status):
                    if category == "todos":
                        closed.add(ranking.normalize(subject))
                pending.clear()
                # A new independent task may follow a completed item.
                sentence = re.split(r"[，,]", sentence)[-1].strip()
                if _closed(sentence) or not _OPEN.search(sentence):
                    continue
            if (len(sentence) > max_chars or activity._HISTORY.search(sentence)
                    or activity._CONDITION.search(sentence) or evidence._UNCERTAIN.search(sentence)):
                continue
            marker = _OPEN.search(sentence) or _UNCHECKED.match(sentence)
            proposed = semantic and meta.get("stage") == "proposed"
            if not marker and not proposed:
                continue
            # A label with no action, or a statement about the label, does
            # not establish an open item. Generic plans need corroboration.
            if marker and marker[0] in ("计划", "准备") and not proposed:
                continue
            action = sentence[marker.end():].strip(" ：:，,。；;！!") if marker else sentence
            if len(action) < 2 or action.startswith(("已", "暂无")) or (supports and not supports(sentence)):
                continue
            pending.append((sentence, proof, _subject(sentence)))
    if (not pending or _closed(title) or activity._HISTORY.search(title)
            or activity._CONDITION.search(title)):
        return Work(closed=tuple(closed), counter=bool(counter or _closed(title)))
    return Work(*pending[-1], tuple(closed), counter)


class Tasks:
    """Resolve only exact same-task closures within this authorized snapshot."""

    def __init__(self):
        self.subjects = {}
        self.closed = {}

    def inspect(self, row, meta, **kwargs):
        item = work(row, meta, **kwargs)
        group = (row["scope"], row["owner"], meta.get("topic", ""), meta.get("branch", ""))
        for subject in item.closed:
            key = (*group, subject)
            self.closed[key] = max(self.closed.get(key, ""), row["updated"])
        if item.quote and item.subject:
            self.subjects[row["id"]] = (*group, item.subject)
        return item

    def open(self, hit):
        key = self.subjects.get(hit.source["id"])
        return key is None or self.closed.get(key, "") < hit.updated

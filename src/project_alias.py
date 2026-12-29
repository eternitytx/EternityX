"""Read-through aliases grounded in live, explicitly confirmed first-party facts."""

import re

import automation_policy as policy
import project_evidence
import project_identity
from ranking import normalize

_NAME = r"[\w.-]{2,36}?"
_FORWARD = re.compile(rf"({_NAME})项目的?(?:简称|别名|也叫|又称|代号)(?:是|为)?[「“]?({_NAME})[」”]?")
_REVERSE = re.compile(rf"[「“]?({_NAME})[」”]?(?:就是|是|为)({_NAME})项目的?(?:简称|别名|代号)")
_UNSAFE = re.compile(r"不是|并非|禁止|不要|假如|假设|曾经|取消|可能|之前|原来|作废|改为|打算|误称|据说|计划|如果|不再|好像|暂定|候选|建议|比如|例如")


def declaration(body):
    text = body.strip().rstrip("。！!")
    if _UNSAFE.search(text):
        return None
    if m := _FORWARD.fullmatch(text):
        topic, alias = m.groups()
    elif m := _REVERSE.fullmatch(text):
        alias, topic = m.groups()
    else:
        return None
    if (not project_identity.key(alias) or not project_identity.key(topic)
            or normalize(topic) == normalize(alias)):
        return None
    return topic, normalize(alias)


def _sources(db, actor, label):
    """Never use free text from imported notes, tools, assistant suggestions or revoked sources."""
    if not actor["private"] or not project_evidence.has_table(db, "learn_events"):
        return
    from adapters.eternityx.learning import analyze
    import automatic
    import evolution

    who = actor["project"], actor["user"]
    # Index lookup by owner and a small set of fact revisions. Only exact literal declarations qualify.
    rows = db.execute("""SELECT n.*,e.client AS device,e.evidence FROM learn_events e
        JOIN notes n ON n.id=e.note AND n.revision=e.applied_revision AND n.owner=e.owner AND n.project=e.project
        WHERE e.project=? AND e.owner=? AND e.origin='user' AND e.channel IN ('codex','hermes')
          AND e.op IN ('confirm','remember') AND e.status IN ('added','updated') AND e.kind='fact'
          AND n.kind='fact' AND n.status='active' AND n.scope='private' AND n.body=e.body AND e.conflict=0
          AND instr(lower(n.body),?)>0
          AND NOT EXISTS(SELECT 1 FROM discovery_index d WHERE d.note=n.id AND d.decision='reject')
          AND NOT EXISTS(SELECT 1 FROM project_records p WHERE p.note=n.id AND p.revision=n.revision)
        ORDER BY e.received DESC,e.id""", (*who, label))
    hidden = None
    for row in rows:
        pair = declaration(row["body"])
        if not pair or pair[1] != label or not policy.paired(db, who, row["device"]):
            continue
        if hidden is None:
            hidden = automatic.projection_exclusions(db, actor) | {
                uid for uid, value in evolution.hints(db, actor).items() if value <= 0}
        if row["id"] in hidden or project_evidence.branch_of(row) != "" or not automatic.may_inject(row, None):
            continue
        check = analyze("user", row["evidence"])
        if check and check["op"] in ("confirm", "remember") and check["body"] == row["body"]:
            yield pair[0], (row["id"], row["revision"])


def resolve(db, actor, name):
    if not name or not project_identity.key(name):
        return None
    found = None
    for topic, ref in _sources(db, actor, normalize(name)):
        if found and normalize(found[0]) != normalize(topic):
            return "", None
        if not found:
            found = topic, ref
    return found


def live(db, actor, reference):
    if (not isinstance(reference, list) or len(reference) != 2 or
            not isinstance(reference[0], str) or type(reference[1]) is not int):
        return False
    row = db.execute("""SELECT body FROM notes WHERE id=? AND revision=? AND project=? AND owner=?
                         AND scope='private' AND status='active'""",
                     (*reference, actor["project"], actor["user"])).fetchone()
    if not row or not (pair := declaration(row[0])):
        return False
    match = resolve(db, actor, pair[1])
    return bool(match and match[1] == tuple(reference))


class SearchName:
    """Owner-configured spelling change for local ranking only.

    No inferred identity, branch anchor, new history permission or prompt
    rewrite. A current name stays searchable after a rename.
    """
    def __init__(self, actor, name, former, phrase, vector):
        self.scope = (actor["project"], actor["user"])
        self.name = normalize(name)
        self.former = normalize(former)
        self.old = self._token(self.former)
        self.new = self._token(self.name)
        self.phrase, self.vector = phrase, vector

    @staticmethod
    def _token(label):
        return re.compile(r"(?<![a-z0-9_])" + re.escape(label) + r"(?![a-z0-9_])", re.I)

    def historical(self, text):
        return self.old.search(text) and not self.new.search(text)

    def matches(self, row, text):
        return (row["scope"] == "private" and (row["project"], row["owner"]) == self.scope
                and self.historical(text))


def search_name(root, actor, query, encoder):
    """Read a bounded local owner manifest. No entries ship with the server."""
    import json
    import os
    import stat
    if not actor["private"] or "/" in query or len(query) > 512:
        return None
    path = root.parent / "config" / "search-names.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src:
            meta = os.fstat(fd)
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                    or meta.st_mode & 0o077 or meta.st_size > 16384):
                return None
            data = json.loads(src.read(16385))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, list) or len(data) > 64:
        return None
    matches = set()
    text = query
    for record in data:
        if (not isinstance(record, dict) or record.get("owner") != actor["user"]
                or record.get("project") != actor["project"]):
            continue
        name, old = record.get("name"), record.get("former")
        if not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z\u3400-\u9fff][A-Za-z0-9 \u3400-\u9fff._-]{1,47}", x)
                   and x == x.strip() for x in (name, old)):
            continue
        token = SearchName._token(normalize(name))
        found = token.search(text)
        if found:
            if SearchName._token(normalize(old)).search(text) or token.search(text, found.end()):
                return None
            matches.add((found.start(), found.end(), name, old))
    if not matches:
        return None
    # Prefer a multi-word spelling over its prefix. Disallow conflicting
    # mappings and any query that spans more than one historical project.
    start, end, name, old = max(matches, key=lambda x: x[1] - x[0])
    if any(a != start or b > end or prior != old for a, b, _, prior in matches):
        return None
    phrase = text[:start] + old + text[end:]
    # This is a local alternative only. Never use it as a signed turn.
    from memory import secret
    if secret(phrase):
        return None
    return SearchName(actor, name, old, phrase, encoder.encode(phrase))

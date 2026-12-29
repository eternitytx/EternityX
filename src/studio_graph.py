"""Studio's local, disposable graph. Never grants access or feeds retrieval."""
from bisect import bisect_right
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import logging
import sys
import threading
import time

import atlas
import library
import studio_timing
import evolution
import file_guard
from ranking import require_reader

LOG = logging.getLogger(__name__)

# A stamp is written in the SAME transaction as the source change. Calls, usage
# counters and session heartbeats are deliberately not graph inputs.
_INPUTS = """
notes members atlas_entries atlas_labels agent_private evolution_events evolution_life
discovery_spaces discovery_index curator_dirty curator_plans catalog_exclusions
managed_tasks managed_support managed_capture memory_events automation_modes
automation_approvals astra_delegation astra_daily_access astra_daily_schedule
astra_daily_books astra_project_runs astra_project_scans astra_semantic_reviews
astra_semantic_jobs astra_full_jobs agent_ledger sources learn_events learn_history
r02_audit r02_decisions fact_sources fact_claims device_keys retrieval_consents
learn_clients automation_existing draft_checks instant_link_access
astra_project_steps project_briefs revisions
""".split()


def install(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS studio_graph_clock(
      project TEXT NOT NULL, owner TEXT NOT NULL, stamp TEXT NOT NULL,
      PRIMARY KEY(project,owner));
    CREATE TABLE IF NOT EXISTS studio_graph_parts(
      project TEXT NOT NULL, owner TEXT NOT NULL, parts TEXT NOT NULL,
      PRIMARY KEY(project,owner));
    CREATE TRIGGER IF NOT EXISTS studio_graph_departure AFTER DELETE ON members BEGIN
      DELETE FROM studio_graph_parts WHERE project=OLD.project AND owner=OLD.user;
    END;
    """)
    _install_workspace_clocks(db)
    # Shared sources may belong to another owner. Invalidate counts for
    # every viewer transactionally, including source moves and replacements.
    db.execute("""CREATE TABLE IF NOT EXISTS studio_source_clock(
                id INTEGER PRIMARY KEY CHECK(id=1), stamp BLOB NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO studio_source_clock VALUES(1,randomblob(16))")
    for op in ("INSERT", "UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS studio_sources_{op} AFTER {op} ON sources
                    BEGIN UPDATE studio_source_clock SET stamp=randomblob(16) WHERE id=1; END""")
    for table in _INPUTS + ["project_records", "r02_fields", "managed_refs", "agent_dispatch"]:
        fields = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if not fields:
            continue
        user = "owner" if "owner" in fields else "user"
        if {"project", user} <= fields:
            source = "SELECT {r}.project,{r}." + user + ",hex(randomblob(16)) WHERE 1"
        elif table in ("project_records", "r02_fields", "revisions"):
            source = "SELECT project,owner,hex(randomblob(16)) FROM notes WHERE id={r}.note"
        elif table in ("managed_refs", "agent_dispatch", "astra_project_steps"):
            source = "SELECT project,owner,hex(randomblob(16)) FROM agent_ledger WHERE job={r}.job"
        else:
            continue
        for op, ref in (("INSERT","NEW"), ("DELETE","OLD"), ("UPDATE","OLD"), ("UPDATE","NEW")):
            if op == "UPDATE" and ref == "NEW" and "project" in fields and user in fields:
                when = f"WHEN OLD.project IS NOT NEW.project OR OLD.{user} IS NOT NEW.{user}"
            else:
                when = ""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS studio_graph_{table}_{op}_{ref}
                AFTER {op} ON {table} {when} BEGIN
                INSERT INTO studio_graph_clock {source.format(r=ref)}
                ON CONFLICT(project,owner) DO UPDATE SET stamp=excluded.stamp;
                END""")


def _install_workspace_clocks(db):
    # Installation is O(1) in existing records. Random generations survive
    # rollback/restore without publishing a count of another member's edits.
    db.execute("""CREATE TABLE IF NOT EXISTS studio_workspace_clock(
        project TEXT NOT NULL, owner TEXT NOT NULL, channel TEXT NOT NULL,
        stamp TEXT NOT NULL, PRIMARY KEY(project,owner,channel))""")
    for table, channel, predicate in (
        ("notes", "shared", "{r}.scope='shared' AND {r}.status='active'"),
        ("sources", "shared", "{r}.scope='shared' AND {r}.lane='library'"),
        ("clients", "access", "{r}.access IN ('read','write')"),
        ("calls", "activity", "1"),
    ):
        owner = "''" if channel == "shared" else "{r}.user"
        for op, ref in (("INSERT", "NEW"), ("DELETE", "OLD"), ("UPDATE", "OLD"), ("UPDATE", "NEW")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS studio_ws_{table}_{op}_{ref}
                AFTER {op} ON {table} WHEN {predicate.format(r=ref)}
                BEGIN INSERT INTO studio_workspace_clock
                VALUES({ref}.project,{owner.format(r=ref)},'{channel}',hex(randomblob(16)))
                ON CONFLICT(project,owner,channel) DO UPDATE SET stamp=excluded.stamp; END""")
        if channel == "shared":
            # INSERT OR REPLACE can silently remove a shared row without
            # firing DELETE. Mark the previous audience before replacement.
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS studio_ws_{table}_replace
                BEFORE INSERT ON {table} BEGIN
                INSERT INTO studio_workspace_clock
                SELECT p.project,'','shared',hex(randomblob(16)) FROM {table} p
                WHERE p.id=NEW.id AND {predicate.format(r="p")}
                ON CONFLICT(project,owner,channel) DO UPDATE SET stamp=excluded.stamp; END""")


def _stamp(db, who, channel):
    row = db.execute("""SELECT stamp FROM studio_workspace_clock
                       WHERE project=? AND owner=? AND channel=?""", (*who, channel)).fetchone()
    return row[0] if row else ""


def workspace_versions(db, actor, queue, categories):
    # Only private, authenticated Studio reads take this path. Content is
    # still filtered on every state read. A version never conveys authority.
    who = actor["project"], actor["user"]
    if categories is not None:
        with studio_timing.phase("library"):
            queue.graph.source_summary(db, actor, categories)
    with studio_timing.phase("clock"):
        tag = file_guard.local_context_tag("graph")
        inputs = (who, version(db, who, queue), tag.hex() if tag else "")
        graph = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()[:24]
        activity = _stamp(db, who, "activity")
        workspace = hashlib.sha256((graph + activity).encode()).hexdigest()[:24]
    return workspace, graph


def version(db, who, queue):
    row = db.execute("SELECT stamp FROM studio_graph_clock WHERE project=? AND owner=?", who).fetchone()
    current = getattr(queue, "_astra_indexes", {}).get(who)
    # A client can expire without a write. An expired evidence source or
    # validity boundary must stop contributing even on an idle server.
    writers = tuple(r[0] for r in db.execute("""SELECT id FROM clients WHERE project=? AND user=?
        AND access='write' AND private=1 AND (expires=0 OR expires>?) ORDER BY id""", (*who,time.time())))
    # Optional schemas may be installed after the worker starts. Keep the
    # live audit boundary even when no trigger existed on their first write.
    audit = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='r02_audit'").fetchone():
        audit = db.execute("SELECT max(seq) FROM r02_audit WHERE project=? AND owner=?", who).fetchone()[0]
    fields = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='r02_fields'").fetchone())
    windows = queue.graph.validity(db, who, row[0] if row else "", fields=fields)
    # The Astra register may finish after the transaction which enqueued it.
    return (row[0] if row else "", current[0].hex() if current else "", writers, windows,
            datetime.now(evolution.ZONE).date().isoformat(), audit,
            _stamp(db, (who[0], ""), "shared"), _stamp(db, who, "access"))


class Parts:
    """Persist positional edges only. Rehydrate from currently eligible rows,
    never from cached text, identities, evidence, model results or permissions."""
    def __init__(self, prior):
        self.prior = prior
        self.next = {}

    @staticmethod
    def _valid(rows, size):
        return isinstance(rows, list) and all(
            isinstance(row, list) and len(row) == 4
            and all(type(i) is int and 0 <= i < size for i in row[:2])
            and isinstance(row[2], str) and row[3] in ("inferred", "explicit")
            for row in rows)

    def resolve(self, eligible, flags, extra, compute):
        material = repr(("v1", list(eligible.values()), flags, extra)).encode()
        key = hashlib.sha256(material).hexdigest()
        names = list(eligible)
        if key in self.prior and self._valid(self.prior[key], len(names)):
            restored = {}
            for i, j, kind, status in self.prior[key]:
                edge = evolution._edge(eligible[names[i]], eligible[names[j]], kind, status, "")
                restored[edge["id"]] = edge
            self.next[key] = self.prior[key]
            return restored
        edges = compute()
        pos = {uid: i for i, uid in enumerate(names)}
        self.next[key] = [[pos[e["source"]], pos[e["target"]], e["kind"], e["status"]]
                          for e in edges.values()]
        return edges


def _pick(row, keys):
    return {k: row[k] for k in keys.split() if k in row}


def _projects(db, actor, queue):
    import project_discovery
    who = actor["project"], actor["user"]
    if not project_discovery.enabled(db, who):
        return {"enabled": False, "groups": []}
    # Keep the same scoped link resolution as discovery. Graph rendering
    # needs no dossier, handover panels, summaries or full review payloads.
    import curator_retrieval
    import astra_register
    import astra_knowledge
    import semantic_store
    with curator_retrieval.reading():
        view = dict(groups=project_discovery.groups(db, actor, queue.store.encoder))
    astra_register.present(db, who, queue, view)
    if not view.get("auto_status"):
        private = astra_knowledge.current(db, who, queue)
        if private and not private.get("building") and (private.get("profiles") or private.get("proposals")):
            view["archives"] = private["profiles"]
            view["semantics"] = semantic_store.view(db, who, queue, private)

    def refs(rows):
        return [_pick(r, "id revision branch role") for r in rows]
    groups = []
    for group in view["groups"]:
        links = []
        for row in group["links"]:
            link = _pick(row, "id revision branch state conflict reason")
            if row.get("derived"):
                link["derived"] = True
            if row.get("anchors"):
                link["anchors"] = refs(row["anchors"])
            if row.get("support"):
                link["support"] = refs([row["support"]])[0]
            links.append(link)
        groups.append(dict(topic=group["topic"], links=links))
    result = dict(enabled=True, groups=groups)
    if "auto_projects" in view or view.get("auto_status"):
        result["auto_projects"] = [dict(_pick(p, "identity name branch"), refs=refs(p["refs"]))
                                   for p in view.get("auto_projects") or []]
        result["auto_status"] = bool(view.get("auto_status"))
        # The home panel needs counts and state, not the project editor.
        # Never replace a redacted project preview with original note text.
        if (view.get("auto_status") and not any("preview" in ref
                for project in view.get("auto_projects") or [] for ref in project["refs"])):
            result["home_status"] = _pick(view["auto_status"],
                "hour state origin day scanned eligible analyzed excluded")
        result["auto_families"] = [
            dict(_pick(f, "name branch parent"), children=[
                dict(identity=e["identity"], evidence=refs(e["evidence"])) for e in f["children"]])
            for f in view.get("auto_families") or []]
    else:
        # Plain links need only the same pending count as the overview.
        # Private archives may have separate presentation rules.
        if not view.get("archives"):
            result["home_pending"] = db.execute(
                "SELECT count(*)" + project_discovery.PENDING + " AND n.project=? AND n.owner=?",
                who).fetchone()[0]
        result["archives"] = [dict(_pick(p, "name branch"), evidence=refs(p.get("evidence", [])),
                                   timeline=refs(p.get("timeline", []))) for p in view.get("archives", [])]
        result["semantics"] = dict(items=[
            dict(_pick(r, "lane branch topic relation status"), refs=refs(r["refs"]))
            for r in view.get("semantics", {}).get("items", [])
            if r["lane"] == "project" and r["status"] == "accepted"])
    return result


def _build(db, actor, queue, parts):
    tree = atlas.handle(db, actor, {"op": "atlas.tree"})
    links = evolution.handle(db, actor, {"op": "evolution.overview"}, queue=queue, graph_parts=parts)
    return {
        "nodes": [_pick(r, "id parent name") for r in tree["nodes"]],
        "items": [_pick(r, "id node revision redacted") for r in tree["items"]],
        "edges": [_pick(r, "source source_revision target target_revision kind status relation")
                  for r in links["edges"]],
        "projects": _projects(db, actor, queue),
    }


@contextmanager
def _interactive_build():
    # A cold projection does CPU work alongside many short file/SQLite
    # operations in the request threads. Let those threads resume promptly
    # after I/O. Only one graph builder runs per service. Restore the process
    # scheduling hint even on cancellation, without changing timeouts.
    previous = sys.getswitchinterval()
    interval = 0.0002
    changed = previous > interval
    if changed:
        sys.setswitchinterval(interval)
    try:
        yield
    finally:
        if changed and abs(sys.getswitchinterval() - interval) < 0.000002:
            sys.setswitchinterval(previous)


@contextmanager
def _projection(store, actor):
    if hasattr(store, "studio_projection"):
        with store.studio_projection(actor, vectors=True) as db:
            yield db
    else:
        with store.db() as db:
            db.execute("BEGIN")
            yield db


class Snapshots:
    def __init__(self, queue):
        self.queue = queue
        self.store = queue.store
        self.ready = {}
        self.lock = threading.Lock()
        self.pending = {}
        self.summaries = {}
        self.boundaries = {}

    def validity(self, db, who, stamp, *, fields):
        # A policy can start or expire at any time of day, without another
        # write. Retain only transition times. Readers still authenticate live.
        key = stamp, fields
        cached = self.boundaries.get(who)
        if cached is None or cached[0] != key:
            rows = db.execute("""SELECT julianday(json_extract(l.policy,'$.starts_at')),
                    julianday(json_extract(l.policy,'$.expires_at'))
                FROM evolution_life l JOIN notes n ON n.id=l.note AND n.revision=l.revision
                WHERE l.project=? AND l.owner=? AND n.project=l.project AND n.owner=l.owner
                  AND n.scope='private' AND n.status='active' AND json_valid(l.policy)
                  AND NOT coalesce(json_extract(l.policy,'$.hold'),0)
                  AND NOT coalesce(json_extract(l.policy,'$.protected'),0)""", who)
            times = [t for row in rows for t in row if t is not None]
            triggers = ["studio_graph_evolution_life_INSERT_NEW"]
            if fields:
                rows = db.execute("""SELECT julianday(json_extract(f.payload,'$.valid_from')),
                        julianday(json_extract(f.payload,'$.valid_until'))
                    FROM r02_fields f JOIN notes n ON n.id=f.note AND n.revision=f.revision
                    WHERE n.project=? AND n.owner=? AND json_valid(f.payload)""", who)
                times.extend(t for row in rows for t in row if t is not None)
                triggers.append("studio_graph_r02_fields_INSERT_NEW")
            edges = tuple(sorted(times))
            if db.in_transaction and all(db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?", (name,)).fetchone()
                    for name in triggers):
                self.boundaries[who] = key, edges
            else:
                self.boundaries.pop(who, None)
        else:
            edges = cached[1]
        now = db.execute("SELECT julianday('now')").fetchone()[0]
        return len(edges), bisect_right(edges, now)

    def source_summary(self, db, actor, categories):
        # The graph worker fills this as part of its normal version check.
        # Cache only aggregates, never source text, sessions or access decisions.
        tag = file_guard.local_context_tag("studio-sources")
        if not db.in_transaction or not actor["private"]:
            return library.summary(db, actor, categories=categories)
        who = actor["project"], actor["user"]
        stamp = db.execute("SELECT stamp FROM studio_source_clock WHERE id=1").fetchone()[0]
        key = stamp, tag
        entry = self.summaries.get(who)
        if entry is None or entry[0] != key:
            counts = {}
            result = library.summary(db, actor, categories=counts)
            entry = key, result, counts
            self.summaries[who] = entry
        if categories is not None:
            categories.update(entry[2])
        return entry[1]

    def _key(self, db, actor, graph_version=None):
        if (actor.get("access") != "studio" or not actor.get("private") or not actor.get("id")
                or actor.get("client") == "Studio Picture Review"):
            raise PermissionError("需要本人的私人管理权限。")
        require_reader(db, actor)
        who = actor["project"], actor["user"]
        return (who, version(db, who, self.queue), file_guard.local_context_tag("graph"),
                graph_version or self.store._versions(db, actor)[1])

    def inline(self, db, actor, graph_version):
        # A state response can carry an already prepared snapshot without
        # making the initial Studio page wait for a rebuild.
        entry = self.ready.get((actor["project"], actor["user"]))
        if entry and entry[0] == self._key(db, actor, graph_version):
            return entry[1]

    def _lookup(self, actor):
        # Never scan the library for an entry which does not exist. The
        # build still validates the reader before projection and delivery.
        entry = self.ready.get((actor["project"], actor["user"]))
        if entry is None:
            return
        with self.store.db() as db:
            db.execute("BEGIN")
            if entry[0] == self._key(db, actor):
                return entry[1]

    @file_guard.local_scan()
    def read(self, actor, *, warm=False):
        hit = self._lookup(actor)
        if hit is not None:
            return hit
        # Single flight. Never hold a live DB transaction while waiting.
        with self.lock:
            hit = self._lookup(actor)
            if hit is not None:
                return hit
            with _interactive_build(), _projection(self.store, actor) as db:
                key = self._key(db, actor)
                who = key[0]
                row = db.execute("SELECT parts FROM studio_graph_parts WHERE project=? AND owner=?", who).fetchone()
                try:
                    prior = json.loads(row[0]) if row else {}
                except ValueError:
                    prior = {}
                parts = Parts(self.pending.get(who, prior) if isinstance(prior, dict) else {})
                result = _build(db, actor, self.queue, parts)
            save = warm and prior != parts.next
            with self.store.db(save) as db:
                if not save:
                    db.execute("BEGIN")
                if key != self._key(db, actor):
                    raise ValueError("图谱来源已更新，请重新加载。")
                if save:
                    db.execute("INSERT OR REPLACE INTO studio_graph_parts VALUES(?,?,?)",
                               (*who, json.dumps(parts.next, separators=(",", ":"))))
            if not warm and prior != parts.next:
                self.pending[who] = parts.next
            else:
                self.pending.pop(who, None)
            self.ready[who] = (key, result)
            return result

    def tick(self):
        with self.store.db() as db:
            actors = [dict(r) for r in db.execute("""
                SELECT c.id,c.project,c.user,c.access,c.private,c.client,c.auto,c.expires,
                       EXISTS(SELECT 1 FROM network_grants WHERE client_id=c.id) network
                FROM clients c JOIN members m USING(project,user)
                WHERE c.access='studio' AND c.private=1 AND (c.expires=0 OR c.expires>?)
                  AND c.client<>'Studio Picture Review' ORDER BY c.created""", (time.time(),))]
        active = {(a["project"], a["user"]): a for a in actors}
        for who in set(self.boundaries) - active.keys():
            self.boundaries.pop(who, None)
        for who in set(self.summaries) - active.keys():
            self.summaries.pop(who, None)
        for who in set(self.ready) - active.keys():
            self.ready.pop(who, None)
            self.pending.pop(who, None)
        for who, actor in active.items():
            if self.queue.stop.is_set():
                break
            try:
                with file_guard.local_scan():
                    entry = self.ready.get(who)
                    if entry:
                        with self.store.db() as db:
                            db.execute("BEGIN")
                            same = entry[0][1:3] == (version(db,who,self.queue), file_guard.local_context_tag("graph"))
                        if same:
                            if who in self.pending:
                                with self.lock, self.store.db(True) as db:
                                    if self.ready.get(who) is entry and self._key(db,actor)==entry[0]:
                                        db.execute("INSERT OR REPLACE INTO studio_graph_parts VALUES(?,?,?)",
                                                   (*who,json.dumps(self.pending[who],separators=(",",":"))))
                                        self.pending.pop(who,None)
                            continue
                    # Warm scoped counts before starting the larger projection.
                    with self.store.db() as db:
                        db.execute("BEGIN")
                        require_reader(db, actor)
                        self.source_summary(db, actor, None)
                    self.read(actor, warm=True)
            except (PermissionError, ValueError):
                self.ready.pop(who, None)
            except Exception as exc:
                LOG.warning("Studio graph refresh deferred (%s)", type(exc).__name__)

    def run(self):
        while not self.queue.stop.is_set():
            try:
                self.tick()
            except Exception:
                LOG.warning("Studio graph worker deferred")
            self.queue.stop.wait(5)

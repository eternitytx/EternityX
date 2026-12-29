"""Run using python -m unittest discover -s tests. No live profiles or model endpoints."""

import concurrent.futures
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from adapters.bridge import EternityX, handle
from adapters.codex_hook import run as codex_hook
from memory import Store
from ranking import feature_cache
from eternityx import app_for
from snapshots import backup, restore


class Stub:
    key = "fixture-vector"
    name = "test"
    dims = 12

    def encode(self, text):
        x = np.zeros(self.dims, dtype="<f4")
        for ch in text:
            x[ord(ch) % self.dims] += 1
        return x / max(1, np.linalg.norm(x))


class MemoryTests(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.tmp = Path(box.name)
        self.s = Store(self.tmp, Stub())
        self.owner = self.grant("A", "Studio", "studio", True)
        self.bob = self.grant("B", "Other", "write", True)
        self.reader = self.grant("A", "Viewer", "read")
        self.writer = self.grant("A", "Harness", "write", True)
        self.authorized = self.grant("A", "Team", "write", True, True)

    def grant(self, user, name, access, private=False, auto=False):
        return self.s.auth(self.s.issue(user, "project", name, access, private, auto))

    def put(self, c=None, **p):
        return self.s.save(c or self.owner, {"title": "标记", "body": "人工验证", "kind": "fact", **p})

    def test_private_decision_details_bound_to_revision(self):
        moment = "2025-01-02T03:04:00+08:00"
        payload = dict(kind="decision", title="蓝杉界面", body="采用双栏布局",
                       decision=dict(occurred_at=moment, evidence="设计评审记录"))
        with self.assertRaises(PermissionError):
            self.s.save(self.writer, payload)
        for change in (dict(kind="fact"), dict(scope="shared"), dict(scope="auto"),
                       dict(decision={"occurred_at":"2099-01-01T00:00:00Z"}),
                       dict(decision={"evidence":"eternityx-key://forbidden"})):
            with self.assertRaises(ValueError):
                self.s.save(self.owner, {**payload, **change})
        self.assertFalse(self.s.state(self.owner)["notes"])
        token = self.s.issue("A", "project", "Studio", "studio", True)
        with TestClient(app_for(self.s, 19741), headers={"Authorization":"Bearer " + token}) as http:
            first = http.post("/v1/memories", json={**payload, "status":"draft"})
            self.assertEqual(first.status_code, 200, first.text)
            note, = http.get("/v1/studio/state").json()["notes"]
            self.assertEqual((note["occurred_at"], note["evidence"]), (moment, "设计评审记录"))
            update = dict(payload, id=note["id"], revision=1,
                          decision={"occurred_at": moment, "evidence":"本人复核"})
            saved = http.post("/v1/memories", json=update)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertGreaterEqual(http.post("/v1/memories", json=update).status_code, 400)
            head, = http.get("/v1/studio/state").json()["notes"]
            self.assertEqual((head["id"], head["revision"], head["occurred_at"], head["evidence"]),
                             (note["id"], 2, moment, "本人复核"))
        self.assertFalse(self.s.state(self.grant("B", "Studio", "studio", True))["notes"])
        self.assertNotIn("evidence", self.s.read(self.writer, head["id"]))

    def test_decision_confirmation_restore_and_explicit_clear(self):
        fields = dict(occurred_at="2024-04-23T09:10:11.123+08:00", evidence="周二讨论")
        data = dict(kind="decision", title="布局", body="采用双栏", scope="private")
        key = self.s.issue("A", "project", "Studio", "studio", True)
        with TestClient(app_for(self.s, 19741), headers={"Authorization": "Bearer " + key}) as http:
            def save(**changes):
                response = http.post("/v1/memories", json=dict(data, **changes))
                self.assertEqual(response.status_code, 200, response.text)
                head, = http.get("/v1/studio/state").json()["notes"]
                self.assertEqual(response.json()["revision"], head["revision"])
                return {k: head[k] for k in fields if k in head}

            self.assertEqual(save(status="draft", decision=fields), fields)
            data["id"] = self.s.state(self.owner)["notes"][0]["id"]
            self.assertEqual(save(revision=1), fields)
            self.assertEqual(save(revision=2, restore=1), fields)
            self.assertEqual(save(revision=3, decision=dict(occurred_at=None, evidence="")), {})
            self.assertEqual(save(revision=4), {})
            self.assertEqual(save(revision=5, decision={"evidence": "另一次讨论"}),
                             dict(occurred_at=None, evidence="另一次讨论"))
            self.assertEqual(save(revision=6, restore=4), {})
            self.assertEqual(save(revision=7, restore=1), fields)
            self.assertEqual(save(revision=8, decision={}), {})
        with self.s.db() as db:
            events = db.execute("""SELECT revision,source,action FROM memory_events
                WHERE note=? AND action='restore_version' ORDER BY revision""", (data["id"],))
            self.assertEqual([tuple(e) for e in events],
                             [(rev, "studio", "restore_version") for rev in (3, 7, 8)])

    def test_decision_cannot_follow_a_rewrite_or_scope_change(self):
        data = dict(kind="decision", title="时间", body="定在周五", scope="private")
        for change in (dict(body="改到周六"), dict(title="另一个会议"), dict(kind="fact"),
                       dict(scope="shared")):
            with self.subTest(change=change):
                first = self.s.save(self.owner, dict(data, decision={"evidence": "会议纪要"}))
                uid = first["id"]
                with self.assertRaises(PermissionError):
                    self.s.save(self.grant("B", "Studio", "studio", True),
                                dict(data, id=uid, revision=1))
                self.s.save(self.owner, dict(data, id=uid, revision=1, **change))
                for rev in (2, 3):
                    item = next(n for n in self.s.state(self.owner)["notes"] if n["id"] == uid)
                    self.assertEqual(item["revision"], rev)
                    self.assertNotIn("evidence", item)
                    self.assertNotIn("occurred_at", item)
                    if rev == 2:
                        self.s.save(self.owner, dict(data, id=uid, revision=rev))

    def test_graph_version_ignores_retrieval_but_tracks_visible_memory(self):
        self.put()
        before = self.s.state(self.owner)
        self.s.search(self.writer, "标记")
        after = self.s.state(self.owner)
        self.assertNotEqual(before["version"], after["version"])
        self.assertTrue(before["graph_version"])
        self.assertEqual(before["graph_version"], after["graph_version"])
        self.put(title="新增关联依据")
        self.assertNotEqual(before["graph_version"], self.s.state(self.owner)["graph_version"])

    def test_scoped_search_read_and_links(self):
        a = self.put()
        public = self.put(scope="shared", related=[a["id"]])
        foreign = self.s.auth(self.s.issue("A", "wrong", "Cli", "read", True))
        for c in (self.bob, self.reader):
            with self.assertRaises(LookupError):
                self.s.read(c, a["id"])
            records = self.s.search(c, "标记")
            self.assertEqual([n["id"] for n in records], [public["id"]])
            self.assertFalse(records[0]["related"])
        self.assertFalse(self.s.search(foreign, "标记"))
        self.assertNotIn(a["id"], {i["id"] for i in self.s.search(self.reader, "标记")})
        self.assertEqual(len(self.s.search(self.writer, "标记")), 2)

    def test_title_index_upgrade_preserves_passages(self):
        self.put(body="分段正文" * 250)
        model = Stub()
        model.key = "chunks3-fixture"
        with self.s.db(True) as db:
            raw = db.execute("SELECT v FROM indexdb.vectors").fetchone()[0]
            db.execute(
                "UPDATE indexdb.vectors SET model=?,v=?", ("chunks2-fixture", raw[4 * model.dims :])
            )
        for _ in range(2):
            upgraded = Store(self.tmp, model)
            with upgraded.db() as db:
                row = db.execute("SELECT model,v FROM indexdb.vectors").fetchone()
                self.assertEqual(tuple(row), (model.key, raw))
            self.assertEqual(len(upgraded.search(self.writer, "分段正文")), 1)

    def test_feature_cache_retains_short_notes_and_evicts_by_size(self):
        features = feature_cache()
        first = features("0", "短文")
        oldest = features("2", "短文")
        for i in range(1, 4096):
            features(str(i), "短文")
        self.assertIs(first, features("0", "短文"))
        second = features("1", "短文")
        features("长", "文" * 2047)
        self.assertIs(first, features("0", "短文"))
        self.assertIs(second, features("1", "短文"))
        self.assertIsNot(oldest, features("2", "短文"))
        self.assertIsNot(features("长", "文" * 2048), features("长", "文" * 2048))

    def test_fresh_index_rebuild_edit_and_archive(self):
        note = self.put(body="旧正文")
        self.s.reindex(force=True)
        self.s.reindex(force=True)
        self.put(id=note["id"], revision=1, body="新正文")
        with self.s.db() as db:
            rows = db.execute("SELECT tokens FROM keywords").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertIn("新正", rows[0][0])
            self.assertNotIn("旧正", rows[0][0])
            self.assertEqual(db.execute("SELECT rev FROM indexdb.vectors").fetchall()[0][0], 2)
        self.put(id=note["id"], revision=2, status="archived")
        with self.s.db() as db:
            self.assertIsNone(db.execute("SELECT id FROM keywords").fetchone())
            self.assertIsNone(db.execute("SELECT id FROM indexdb.vectors").fetchone())

    def test_first_revision_fast_path_does_not_skip_repair(self):
        note = self.put(body="首次写入")
        uid = note["id"]
        with self.s.db(True) as db:
            row = db.execute("SELECT * FROM notes WHERE id=?", (uid,)).fetchone()
            self.s.index(db, row)
            self.assertEqual(db.execute("SELECT count(*) FROM keywords").fetchone()[0], 1)
            db.execute("DELETE FROM indexdb.vectors WHERE id=?", (uid,))
            db.execute("UPDATE keywords SET tokens='过期关键词' WHERE id=?", (uid,))
        self.s.reindex()
        with self.s.db() as db:
            tokens, = db.execute("SELECT tokens FROM keywords WHERE id=?", (uid,)).fetchall()
            self.assertIn("首次", tokens[0])
            self.assertNotIn("过期", tokens[0])
            self.assertEqual(db.execute("SELECT rev FROM indexdb.vectors").fetchone()[0], 1)

    def test_first_revision_skips_fts_delete_but_reactivation_refreshes_content(self):
        statements = []
        original = self.s.index

        def trace(db, note, **kwargs):
            db.set_trace_callback(statements.append)
            return original(db, note, **kwargs)

        with patch.object(self.s, "index", side_effect=trace):
            note = self.put(status="draft")
            self.assertFalse(any("DELETE FROM keywords " in sql for sql in statements))
            self.put(id=note["id"], revision=1, body="采纳后文字")
            self.assertTrue(any("DELETE FROM keywords " in sql for sql in statements))
        with self.s.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM keywords").fetchone()[0], 1)
            self.assertIn("采纳", db.execute("SELECT tokens FROM keywords").fetchone()[0])
            self.assertEqual(db.execute("SELECT rev FROM indexdb.vectors").fetchone()[0], 2)

    def test_cached_view_observes_external_edits_and_archive(self):
        note = self.put(scope="shared")
        self.s.search(self.reader, "标记")
        view = self.s.vectors.snapshot
        self.s.search(self.reader, "标记")
        self.assertIs(view, self.s.vectors.snapshot)
        other = Store(self.tmp, Stub())
        other.save(
            self.owner, dict(id=note["id"], revision=1, title="更改", body="新正文", scope="shared")
        )
        result = self.s.search(self.reader, "更改")
        self.assertEqual(result[0]["body"], "新正文")
        self.assertIsNot(view, self.s.vectors.snapshot)
        other.save(
            self.owner,
            dict(id=note["id"], revision=2, title="更改", body="新正文", status="archived"),
        )
        self.assertEqual(self.s.search(self.reader, "更改"), [])

    def test_concurrent_search_keeps_permissions_and_audits(self):
        private = self.put()
        public = self.put(scope="shared")
        actors = [self.writer, self.reader, self.bob] * 8
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda actor: self.s.search(actor, "标记"), actors))
        for actor, hits in zip(actors, results):
            expected = {public["id"]}
            if actor == self.writer:
                expected.add(private["id"])
            self.assertEqual({n["id"] for n in hits}, expected)
            self.assertEqual(len(hits), len(expected))
        with self.s.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM calls").fetchone()[0], len(actors))

    def test_ingest_write_bounds(self):
        with self.assertRaises(PermissionError):
            self.put(self.reader)
        with self.assertRaises(PermissionError):
            self.put(self.writer, scope="shared")
        with self.assertRaises(ValueError):
            self.put(self.writer, body="密码：testing")
        with self.assertRaises(ValueError):
            self.put(self.writer, body="Bearer 123456789")
        with self.assertRaises(ValueError):
            self.put(self.writer, related=["bad"])
        with self.assertRaises(PermissionError):
            self.put(self.writer, id="no")

    def test_auto_share_is_grant_and_content_gated(self):
        p = dict(
            kind="experience", title="团队经验·备份", body="先恢复验证，再清理缓存。", scope="auto"
        )
        self.assertEqual(self.put(self.writer, **p)["scope"], "private")
        self.assertEqual(self.put(self.authorized, **p)["scope"], "shared")
        self.assertEqual(self.put(self.authorized, **dict(p, body="涉及个人住址"))["scope"], "private")
        self.assertEqual(self.put(self.authorized, **dict(p, kind="decision"))["scope"], "private")
        self.assertEqual(self.put(self.authorized, **dict(p, status="draft"))["scope"], "private")

    def test_retrieval_trace_is_scoped_and_never_stores_query_or_candidate_text(self):
        self.put()
        self.put(title="标记乙")
        other = self.grant("B", "Studio", "studio", True)
        self.put(other, title="标记丙")
        query = "标记"
        self.s.search(self.writer, query, 1)
        call = self.s.state(self.owner)["calls"][0]
        t = call["trace"]
        self.assertEqual((t["indexed"], t["lexical"], t["candidates"], t["ranked"]), (2, 2, 2, 1))
        self.assertEqual(t["returned"], len(call["hits"]))
        self.assertEqual(t["filtered"], 0)
        self.assertFalse(t["automatic"])
        self.assertTrue(all(isinstance(v, int) and v >= 0 for v in t.values()))
        self.assertGreaterEqual(t["total_us"], sum(v for k, v in t.items()
                                                if k.endswith("_us") and k != "total_us"))
        self.assertNotIn(query, json.dumps(call, ensure_ascii=False))
        self.assertFalse(self.s.state(other)["calls"])
        with self.s.db(True) as db:
            db.execute("DELETE FROM calls WHERE id=?", (call["id"],))
            self.assertFalse(db.execute("SELECT 1 FROM retrieval_traces").fetchone())
            db.execute("INSERT INTO calls VALUES(?,?,?,?,?,?,?)",
                       ("legacy", "project", "A", "old", "2025-01-01", "digest", "[]"))
        self.assertNotIn("trace", self.s.state(self.owner)["calls"][0])

    def test_retrieval_trace_covers_empty_and_filtered_context(self):
        self.s.search(self.reader, "无候选")
        t = self.s.state(self.owner)["calls"][0]["trace"]
        self.assertEqual((t["indexed"], t["returned"]), (0, 0))
        self.put(title="标记", body="标记")
        # Force a lexical match with a weak vector, below the automatic threshold.
        with patch.object(self.s.encoder, "encode", return_value=np.zeros(Stub.dims, dtype="<f4")):
            self.assertEqual(self.s.context(self.writer, "标记")["items"], [])
        t = self.s.state(self.owner)["calls"][0]["trace"]
        self.assertTrue(t["automatic"])
        self.assertEqual((t["ranked"], t["filtered"], t["returned"]), (1, 1, 0))

    def test_revision_revoke_and_restore(self):
        shared = self.put(scope="shared")
        viewer = self.grant("B", "Studio", "studio", True)
        self.s.search(viewer, "标记")
        self.assertEqual(len(self.s.state(viewer)["calls"][0]["hits"]), 1)
        with self.assertRaises(PermissionError):
            self.put(viewer, id=shared["id"], revision=1)
        edited = self.put(id=shared["id"], revision=1, body="改为私有")
        self.assertEqual(edited["revision"], 2)
        with self.assertRaises(ValueError):
            self.put(id=shared["id"], revision=1)
        old = self.s.state(viewer)["calls"][0]
        self.assertFalse(old["hits"])
        self.assertEqual(old["trace"]["returned"], 1)
        self.assertNotIn(shared["id"], str(old))
        self.assertFalse(self.s.state(viewer)["notes"])
        self.assertFalse(self.s.search(self.reader, "标记"))
        restored = self.put(id=shared["id"], revision=2, restore=1)
        self.assertEqual(restored["body"], "人工验证")
        self.assertEqual(restored["scope"], "private")
        self.assertEqual(restored["status"], "draft")
        self.assertFalse(self.s.search(self.writer, "标记"))

    def test_conflict_and_archiving(self):
        original = self.put(self.writer)
        draft = self.put(self.writer, body="冲突内容")
        self.assertEqual(draft["status"], "draft")
        self.assertEqual([n["id"] for n in self.s.search(self.writer, "标记")], [original["id"]])
        self.put(id=original["id"], revision=1, status="archived")
        self.assertFalse(self.s.search(self.writer, "标记"))

    def test_retry_without_event_key_is_limited_to_one_issued_credential(self):
        args = dict(status="draft", title="巡检索引", body="巡检图按仓位归档。")
        other = self.grant("A", "Harness", "write", True)
        first = self.s.save(self.writer, args)
        self.assertEqual(first["id"], self.s.save(self.writer, args)["id"])
        self.assertNotEqual(first["id"], self.s.save(other, args)["id"])
        self.assertNotEqual(first["id"], self.s.save(self.writer, dict(args, event_id="another"))["id"])

    def test_idempotency_concurrent(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            calls = list(pool.map(lambda i: self.put(self.writer, event_id="same"), range(14)))
        self.assertEqual(len({n["id"] for n in calls}), 1)
        with self.assertRaises(ValueError):
            self.put(self.writer, event_id="same", body="不允许篡改")
        with self.s.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM revisions").fetchone()[0], 1)

    def test_persistent_backup_and_index_rebuild(self):
        n = self.put(body="记忆备份恢复验证")
        backup(self.s, self.tmp / "snapshot")
        restore(self.tmp / "snapshot", self.tmp / "recovery", Stub())
        self.assertRaises(
            FileExistsError, restore, self.tmp / "snapshot", self.tmp / "recovery", Stub()
        )
        f = self.tmp / "snapshot/manifest.json"
        f.write_text(f.read_text().replace('"sha256": "', '"sha256": "x'))
        self.assertRaises(ValueError, restore, self.tmp / "snapshot", self.tmp / "failure", Stub())
        self.assertFalse((self.tmp / "failure").exists())
        recovered = Store(self.tmp / "recovery", Stub())
        with self.assertRaises(PermissionError):
            recovered.search(self.writer, "备份恢复")
        with self.assertRaises(PermissionError):
            recovered.read(self.writer, n["id"])
        with recovered.db() as db:
            self.assertEqual(db.execute("select count(*) from clients").fetchone()[0], 0)
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
        reader = recovered.auth(recovered.issue("A", "project", "New access", "read", True))
        self.assertEqual(recovered.search(reader, "备份恢复")[0]["id"], n["id"])
        recovered.reindex(True)
        self.assertEqual(recovered.read(reader, n["id"])["body"], "记忆备份恢复验证")

    def test_long_text_and_log_minimization(self):
        self.put(body="分段正文" * 250 + "唯一尾部关键词")
        self.assertTrue(self.s.search(self.writer, "尾部关键词")[0]["keyword"])
        with self.s.db() as db:
            self.assertGreater(
                db.execute("select length(v) from indexdb.vectors").fetchone()[0], 4 * Stub.dims
            )
            row = db.execute("select query,hits from calls").fetchone()
            self.assertNotIn("尾部关键词", str(tuple(row)))
        self.assertFalse(self.s.context(self.writer, "OK")["text"])

    def test_assist_requires_explicit_consent(self):
        from assist import Assistant

        a = Assistant("http://127.0.0.1:8765/fixture", "test", None)
        with (
            patch.object(Assistant, "config", return_value=a),
            patch.object(Assistant, "refine") as invoke,
            TestClient(app_for(self.s, 19741)) as http,
        ):
            h = {"authorization": "Bearer " + self.s.issue("A", "project", "Studio", "studio", True)}
            item = dict(text="记忆片段", host="127.0.0.1:8765", model="test", consent=False)
            for data in [
                item,
                dict(item, consent=True, model="other"),
                dict(item, consent=True, host="wrong"),
            ]:
                self.assertEqual(http.post("/v1/studio/refine", json=data, headers=h).status_code, 403)
            invoke.assert_not_called()
            invoke.return_value = {"title": "草稿"}
            self.assertEqual(
                http.post("/v1/studio/refine", json=dict(item, consent=True), headers=h).status_code,
                200,
            )
            invoke.assert_called_once_with("记忆片段")
            self.assertFalse(self.s.state(self.owner)["notes"])

    def test_studio_version_expires_policy_without_a_structured_table(self):
        from types import SimpleNamespace
        import studio_graph

        note = self.put()
        q = SimpleNamespace(store=self.s)
        q.graph = studio_graph.Snapshots(q)
        with self.s.db(True) as db:
            studio_graph.install(db)
            db.execute("""INSERT INTO evolution_life(project,owner,note,revision,policy)
                VALUES('project','A',?,1,?)""", (note["id"], '{"expires_at":"2031-04-21T10:30:00Z"}'))
            edge = db.execute("SELECT julianday('2031-04-21T10:30:00Z')").fetchone()[0]
            now = edge - .01
            db.create_function("julianday", 1, lambda value: now if value == "now" else (edge if value else None))
            before = studio_graph.version(db, ("project","A"), q)
            now = edge
            self.assertNotEqual(before, studio_graph.version(db, ("project","A"), q))

    def test_studio_version_crosses_validity_without_writes(self):
        from types import SimpleNamespace
        import studio_graph

        note = self.put()
        q = SimpleNamespace(store=self.s)
        with self.s.db(True) as db:
            db.execute("CREATE TABLE r02_fields(note TEXT,revision INTEGER,payload TEXT)")
            studio_graph.install(db)
            db.execute("INSERT INTO r02_fields VALUES(?,1,?)",
                       (note["id"], '{"valid_until":"2030-01-01T00:00:00Z"}'))
        self.s._catalog_queue = q
        q.graph = studio_graph.Snapshots(q)
        with self.s.db(True) as db:
            edge = db.execute("SELECT julianday('2030-01-01')").fetchone()[0]
            before = edge - 1
            db.create_function("julianday", 1, lambda value: before if value == "now" else (edge if value else None))
            first = self.s.version(db, self.owner)
            before = edge
            expired = self.s.version(db, self.owner)
            self.assertNotEqual(first, expired)
            db.execute("UPDATE r02_fields SET payload='{}'")
            self.assertNotEqual(expired, self.s.version(db, self.owner))
            self.assertEqual(q.graph.boundaries[("project", "A")][1], ())

    def test_workspace_clocks_are_transactional_and_scoped(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import studio_graph

        other = self.grant("B", "Studio", "studio", True)
        q = SimpleNamespace(store=self.s)
        with self.s.db(True) as db:
            studio_graph.install(db)
        self.s._catalog_queue = q
        q.graph = studio_graph.Snapshots(q)

        def read(actor):
            with self.s.db() as db, patch.object(q.graph, "source_summary", side_effect=AssertionError):
                db.execute("BEGIN")
                sql = []
                db.set_trace_callback(sql.append)
                result = self.s.version(db, actor)
                self.assertFalse(any("FROM notes " in statement or "FROM sources " in statement
                                     for statement in sql))
                return result

        baseline = read(other)
        initial = read(self.owner)
        note = self.put()
        self.assertNotEqual(initial, read(self.owner))
        self.assertEqual(baseline, read(other))
        state = self.s.state(self.owner)
        self.assertEqual(state["version"], read(self.owner))
        with self.s.db(True) as db:
            db.execute("UPDATE notes SET scope='shared' WHERE id=?", (note["id"],))
            self.assertNotEqual(baseline, self.s.version(db, other))
            db.rollback()
        self.assertEqual(baseline, read(other))
        with self.s.db(True) as db:
            db.execute("UPDATE notes SET scope='shared' WHERE id=?", (note["id"],))
        shared = read(other)
        self.assertNotEqual(baseline, shared)
        with self.s.db(True) as db:
            db.execute("""INSERT OR REPLACE INTO notes SELECT id,project,owner,client,title,body,kind,
                       'private',status,related,revision,created,updated,idem,origin FROM notes WHERE id=?""",
                       (note["id"],))
        self.assertNotEqual(shared, read(other))
        state = self.s.state(self.owner)
        with self.s.db(True) as db:
            db.execute("INSERT INTO calls VALUES('call','project','A','test','1','hello','[]')")
        self.assertNotEqual(state["version"], read(self.owner))
        self.assertEqual(state["graph_version"], self.s.state(self.owner)["graph_version"])
        previous = read(self.owner)
        self.grant("A", "Read only", "read")
        self.assertNotEqual(previous, read(self.owner))

    def test_studio_precomputed_source_summary(self):
        from types import SimpleNamespace
        import studio_graph

        cache = studio_graph.Snapshots(SimpleNamespace(store=self.s))
        other = self.grant("B", "Studio", "studio", True)
        with self.s.db(True) as db:
            studio_graph.install(db)
            db.execute("INSERT INTO sources VALUES(" + ",".join(["?"] * 18) + ")",
                       ("s", "k", "h", "", "", "", "", "project", "A", "private",
                        "work", "library", "title", "text", "", "", "", ""))
            self.assertEqual(cache.source_summary(db, self.owner, None), (1, 1))
            counts = {}
            cache.source_summary(db, self.owner, counts)
            self.assertEqual(counts, {"work": 1})
            self.assertEqual(cache.source_summary(db, other, None), (0, None))
            db.execute("UPDATE sources SET scope='shared', category='topic'")
            counts = {}
            self.assertEqual(cache.source_summary(db, other, counts), (1, 1))
            self.assertEqual(counts, {"topic": 1})
            db.execute("DELETE FROM sources")
            self.assertEqual(cache.source_summary(db, self.owner, None), (0, None))

    def test_auth_and_http_revocation(self):
        with TestClient(app_for(self.s, 19741)) as http:
            self.assertEqual(http.get("/v1/studio/state").status_code, 401)
            ticket = self.s.issue("A", "project", "Studio", "ticket", True, ttl=10)
            self.assertEqual(
                http.get("/v1/studio/state", headers={"authorization": "Bearer " + ticket}).status_code,
                403,
            )
            logged = http.post("/v1/login", json={"ticket": ticket})
            self.assertEqual(logged.status_code, 200)
            self.assertEqual(http.post("/v1/login", json={"ticket": ticket}).status_code, 403)
            h = {"authorization": "Bearer " + logged.json()["token"]}
            no = http.post("/v1/studio/clients", json={"client": "x", "access": "write"}, headers=h)
            self.assertEqual(no.status_code, 400)
            key = http.post("/v1/studio/clients", json={"client": "x"}, headers=h).json()["token"]
            ch = {"authorization": "Bearer " + key}
            self.assertEqual(http.get("/v1/studio/state", headers=ch).status_code, 403)
            self.assertEqual(
                http.post("/v1/memories", json={"title": "a", "body": "b"}, headers=ch).status_code, 403
            )
            self.assertEqual(http.get("/v1/capabilities", headers=ch).status_code, 200)
            self.assertEqual(
                http.post(
                    "/v1/memories", json={"title": "a", "body": "b", "project": "wrong"}, headers=h
                ).status_code,
                422,
            )
            self.assertEqual(
                http.get(
                    "/v1/capabilities", headers={**h, "origin": "https://example.com"}
                ).status_code,
                403,
            )
            clients = http.get("/v1/studio/state", headers=h).json()["clients"]
            uid = next(c["id"] for c in clients if c["client"] == "x")
            self.assertTrue(http.delete("/v1/studio/clients/" + uid, headers=h).json()["revoked"])
            self.assertEqual(http.get("/v1/capabilities", headers=ch).status_code, 403)
            self.assertEqual(http.post("/v1/studio/logout", json={}, headers=h).status_code, 200)
            self.assertEqual(http.get("/v1/studio/state", headers=h).status_code, 403)

    def config(self, **opts):
        path = self.tmp / "config.json"
        path.write_text(
            json.dumps(dict(url="http://127.0.0.1:19741", token="test", cwd=str(self.tmp)) | opts)
        )
        path.chmod(0o600)
        return path

    def test_clients_do_not_read_other_workspaces(self):
        p = self.config()
        with patch.object(EternityX, "request", return_value={"text": "limited"}) as f:
            ev = {"hook_event_name": "UserPromptSubmit", "prompt": "今天工作", "cwd": str(self.tmp)}
            self.assertEqual(codex_hook(dict(ev, cwd="/"), p), {})
            self.assertEqual(codex_hook(dict(ev, agent_id="child"), p), {})
            self.assertEqual(codex_hook(dict(ev, prompt="密码:1"), p), {})
            f.assert_not_called()
            self.assertEqual(codex_hook(ev, p)["hookSpecificOutput"]["additionalContext"], "limited")

    def test_space_membership_and_revocation(self):
        import spaces

        owner = self.owner
        b = self.s.issue("B", "project", "Cli_B", "read", True)
        separate = self.s.issue("B", "private-space", "Cli_private", "read", True)
        with self.assertRaises(PermissionError):
            spaces.membership(self.s, dict(self.bob, access="studio"), "A", True)
        spaces.membership(self.s, owner, "B", True)
        with self.assertRaises(PermissionError):
            self.s.auth(b)
        self.assertEqual(self.s.auth(separate)["project"], "private-space")
        with self.assertRaises(PermissionError):
            spaces.switch(self.s, owner, "private-space", False)
        spaces.membership(self.s, owner, "B", False)
        new = self.s.auth(spaces.switch(self.s, owner, "additional", True)["token"])
        self.assertEqual(new["project"], "additional")
        self.assertEqual(set(spaces.info(self.s, new)["projects"]), {"project", "additional"})
        self.assertTrue(self.s.state(new)["notes"] == [])
        with self.assertRaises(ValueError):
            spaces.switch(self.s, new, "project", True)

    def test_capture_modes_and_queue(self):
        x = EternityX(self.config())
        ev = dict(event="after_turn", role="user", text="记住：青枫项目已经验收")
        self.assertEqual(handle(x, ev)["status"], "ignored")
        x = EternityX(self.config(capture="drafts", offline_queue=True))
        self.assertEqual(handle(x, dict(ev, role="assistant"))["status"], "ignored")
        self.assertEqual(handle(x, dict(ev, text="记住：密钥=测试"))["status"], "ignored")
        with patch.object(x, "request", side_effect=OSError()):
            for _ in range(2):
                self.assertEqual(handle(x, ev)["status"], "queued")
        y = EternityX(self.config(capture="drafts", offline_queue=True, token="another"))
        self.assertEqual(y.flush(), 0)
        with patch.object(x, "request", return_value={"status": "draft"}) as f:
            self.assertEqual(x.flush(), 1)
            self.assertEqual(x.flush(), 0)
            handle(x, dict(ev, text="项目决定保存草稿。不要带入后面的内容。"))
            data = f.call_args.args[1]
            self.assertEqual(data["body"], "项目决定保存草稿")
            self.assertEqual(data["status"], "draft")
        self.assertEqual(x.cache.stat().st_mode & 0o077, 0)

    def test_client_rejects_insecure_config(self):
        p = self.config()
        p.chmod(0o644)
        with self.assertRaises(PermissionError):
            EternityX(p)
        with self.assertRaises(ValueError):
            EternityX(self.config(url="http://example.com"))


if __name__ == "__main__":
    unittest.main()

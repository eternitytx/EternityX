"""Synthetic local Ask tests. No user store, network or model service."""

from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

import agent_ask as ask
import ask_candidates as candidates
import ask_routes as routes
from memory import Store


class Encoder:
    key = "synthetic-ask"
    dims = 2

    def encode(self, text):
        similar = any(word in text for word in ("待办", "别忘了", "还需要", "申请单"))
        return np.asarray([1., 0.] if similar else [0., 1.], dtype="<f4")


class Candidates(TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(TemporaryDirectory()), Encoder())
        self.actor = self.client()
        self.query = ask.Request(query="还有哪些待办？", topic="青枫", branch="dev")

    def client(self, name="a", project="demo", private=True):
        return self.store.auth(self.store.issue(name, project, "Fixture", "studio", private))

    def save(self, body, *, title="项目摘录", actor=None, branch="dev", topic="青枫", evidence="", **kw):
        if topic:
            kw["record"] = dict(topic=topic, branch=branch, evidence=evidence)
        return self.store.save(actor or self.actor, dict(title=title, body=body, **kw))

    def refs(self, *sources, query=None, **kw):
        return candidates.candidate_refs(self.store, self.actor, query or self.query, sources, **kw)

    def test_open_statement_and_later_closure(self):
        a = self.save("待办：补齐签字。")
        b = self.save("上阶段资料已完成。还需要把合同发给客户。")
        self.save("待办：确认场地（已完成）")
        self.save("待办：核实收货。后来已撤销。")
        self.save("待办：核对票据。", evidence="该事项已取消。")
        self.save("如果有空，待办：安排接送。")
        self.save("待办：发出请帖。")
        self.save("发出请帖已完成。")
        for mode in ("smart", "fast"):
            reply = ask.collect(self.store, self.actor, self.query.model_copy(update=dict(depth=mode)))
            self.assertEqual({s["id"] for s in reply["sources"]}, {a["id"], b["id"]})
            self.assertIn("还需要把合同发给客户。", reply["answer"])
            self.assertNotIn("已完成", reply["answer"])
            self.assertNotIn("本人确认", reply["answer"])
            self.assertTrue(reply["needs_review"])

    def test_semantic_candidates_include_counterevidence_without_local_assertion(self):
        original = self.save("待办：登记物品。")
        lead = self.save("别忘了把钥匙带到前台。")
        closed = self.save("待办：清点货架（已完成）。")
        self.save(lead["body"], title="另一份摘录")
        query = self.query.model_copy(update=dict(limit=1))
        local = ask.collect(self.store, self.actor, query)
        self.assertEqual([s["id"] for s in local["sources"]], [original["id"]])
        with patch("socket.socket", side_effect=AssertionError), \
             patch.object(self.store, "search", side_effect=AssertionError), \
             patch.object(routes, "mixed", wraps=routes.mixed) as mixed:
            refs = self.refs(*local["sources"], query=query)
        self.assertEqual(mixed.call_count, 1)
        self.assertEqual(refs[0], (original["id"], 1))
        self.assertEqual(len(refs), 3)
        self.assertIn((closed["id"], 1), refs)
        self.assertEqual(len(self.refs(limit=1)), 1)
        self.assertEqual(self.refs(limit=0), [])

    def test_scope_filters_seeds_and_all_new_candidates(self):
        ok = self.save("还需要核实凭单。")
        blocked = self.save("待办：核对库存。")
        old = self.save("待办：旧版。")
        self.save("待办：修订后版本。", id=old["id"], revision=1)
        excluded = [self.save("待办：请核实材料。", **kwargs) for kwargs in (
            dict(actor=self.client("b")), dict(actor=self.client(project="elsewhere")),
            dict(topic="紫藤"), dict(branch="Dev"), dict(status="draft"), dict(status="archived"),
            dict(topic="", scope="shared"), dict(evidence="禁止外发"), dict(title="仅供本人"),
        )]
        self.save("待办：核对收据。" + "补充细节。" * 100 + "参考 https://example.invalid/guide")
        hints = SimpleNamespace(hints=lambda *_: {blocked["id"]: 0.})
        with patch.object(routes, "evolution", hints):
            self.assertEqual(self.refs(old, *excluded), [(ok["id"], 1)])
        for actor in (self.client(private=False), dict(self.actor, user="b")):
            with self.assertRaises(PermissionError):
                candidates.candidate_refs(self.store, actor, self.query, [ok])

    def test_local_only_marker_excluded_before_vector_scoring_and_branch_selection(self):
        visible = self.save("申请单送审。")
        private = self.save("申请单签名。", branch="other")
        with self.store.db(True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS agent_private(project TEXT, owner TEXT, note TEXT)")
            db.execute("INSERT INTO agent_private VALUES('demo','a',?)", (private["id"],))
        with patch.object(routes, "semantic", wraps=routes.semantic) as rank:
            self.assertEqual(self.refs(private, query=ask.Request(query="申请单")), [(visible["id"], 1)])
        self.assertIn("agent_private", rank.call_args.args[2][0])

    def test_time_and_long_question_exact_tail_apply_even_to_seeds(self):
        active = self.save("申请单 Q-71 待办：送审。")
        other = self.save("申请单 Q-710 待办：送审。")
        old = self.save("申请单 Q-71 待办：盖章。")
        with self.store.db(True) as db:
            db.execute("UPDATE notes SET updated=? WHERE id=?", ("2001-01-01T12:00:00+00:00", old["id"]))
        query = self.query.model_copy(update=dict(query="今天" + "请帮我核对" * 60 + "申请单 Q-71"))
        self.assertEqual(self.refs(other, old, query=query), [(active["id"], 1)])
        self.assertFalse(self.refs(active, query=ask.Request(query="今天昨天的申请单")))
        self.assertFalse(self.refs(active, query=ask.Request(query="申请单禁止外发")))

    def test_no_unscoped_category_or_mixing_and_hard_cap(self):
        self.save("还需要确认交付。", branch="Dev")
        for i in range(9):
            self.save(f"还需要确认交付第{i}批。")
        self.assertEqual(len(self.refs(limit=999)), 8)
        self.assertFalse(self.refs(query=ask.Request(query=self.query.query)))
        self.assertFalse(self.refs(query=ask.Request(query="确认交付")))
        off = SimpleNamespace(tune=lambda *_: {"semantic_weight": 0})
        with patch.object(routes, "adaptation", off), \
             patch.object(self.store.vectors, "batches", side_effect=AssertionError):
            self.assertEqual(len(self.refs()), 8)

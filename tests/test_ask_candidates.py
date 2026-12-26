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

    def test_only_lan_can_raise_the_ceiling_and_reserve_room_for_a_correction(self):
        correction = self.save("更正：纸鸢风速上限尚未确定。")
        for i in range(34):
            self.save(f"纸鸢风速上限为第{i}档。")
        question = self.query.model_copy(update=dict(query="纸鸢风速上限", limit=1))
        for setting in (False, 1, "true"):
            self.assertEqual(len(self.refs(query=question, limit=120, scoped_rerank=setting)), 8)
        refs = self.refs(query=question, limit=120, scoped_rerank=True)
        self.assertEqual(len(set(refs)), 24)
        self.assertIn((correction["id"], 1), refs[:4])
        self.assertEqual(len(self.refs(query=question, limit=13, scoped_rerank=True)), 13)

    def test_reformulations_are_secondary_lexical_routes_under_original_exact_filters(self):
        direct = self.save("云堤测绘 2026年12月16日 Q-71。")
        alternate = self.save("断面图纸 2026年12月16日 Q-71。")
        self.save(alternate["body"], title="复印件")
        self.save("断面图纸 2026年12月16日 Q-72。")
        self.save("断面图纸 2026年12月17日 Q-71。")
        self.save("断面图纸 2026年12月16日 Q-71。", branch="Dev")
        self.save("断面图纸 2026年12月16日 Q-71。", topic="其他")
        self.save("断面图纸 2026年12月16日 Q-71。", evidence="不可外发")
        self.save("断面图纸 2026年12月16日 Q-71。" + "例行清点。" * 300 + "仅供本人")
        self.store.encoder = None
        q = self.query.model_copy(update=dict(query="云堤测绘 2026年12月16日 Q-71"))
        opts = dict(query=q, probes=("断面图纸", "断面图纸", "仅供本人"))
        # The primary query shares an exact code with the variant; check a
        # code-free query separately to isolate the keyword-only route.
        refs = self.refs(direct, scoped_rerank=True, **opts)
        self.assertEqual(refs[0], (direct["id"], 1))
        self.assertEqual(len(refs), 2)
        q = self.query.model_copy(update=dict(query="单独的手绘稿"))
        self.assertFalse(self.refs(query=q, probes=("断面图纸",)))
        self.assertTrue(self.refs(query=q, probes=("断面图纸",), scoped_rerank=True))
        self.assertFalse(self.refs(query=ask.Request(query="有哪些待办？"),
                                   probes=("断面图纸",), scoped_rerank=True))

    def test_semantic_probe_and_query_are_distinct_and_bounded(self):
        target = self.save("别忘了把凭单装进蓝色文件袋。", topic="")
        q = ask.Request(query="云堤清单登记")
        self.assertFalse(self.refs(query=q, scoped_rerank=True))
        probes = ("申请单办理规则", "仅供本人", "申请单办理规则", "超过上限")
        with patch.object(self.store.encoder, "encode", wraps=self.store.encoder.encode) as encode, \
             patch("socket.socket", side_effect=AssertionError):
            self.assertEqual(self.refs(query=q, probes=probes, scoped_rerank=True), [(target["id"], 1)])
        self.assertEqual([call.args[0] for call in encode.call_args_list], [q.query, probes[0]])
        with self.store.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM calls LIMIT 1").fetchone())

    def test_graph_uses_authorized_current_edges_and_never_crosses_a_branch(self):
        far = self.save("第二跳不应进入。")
        other = self.save("紫色门票。", related=[far["id"]])
        excluded = [self.save(body, **kw) for body, kw in (
            ("兄弟分支。", dict(branch="Dev")), ("隐藏。", dict(evidence="禁止外发")),
            ("门口指示牌。", dict(topic="西苑")), ("仅供本人。", {}),
            ("普通记忆。", dict(topic="")), ("不应进入。", {}))]
        root = self.save("植物展台入场路线。", related=[n["id"] for n in [other, *excluded]])
        with self.store.db(True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS agent_private(project TEXT, owner TEXT, note TEXT)")
            db.execute("INSERT INTO agent_private VALUES('demo','a',?)", (excluded[-1]["id"],))
        self.store.encoder = None
        q = ask.Request(query="植物展台入场路线")
        self.assertEqual(self.refs(root, query=q), [(root["id"], 1)])
        refs = self.refs(root, query=q, scoped_rerank=True)
        self.assertEqual(refs, [(root["id"], 1), (other["id"], 1)])
        self.save("封存。", id=other["id"], revision=1, status="archived")
        self.assertEqual(self.refs(root, query=q, scoped_rerank=True), [(root["id"], 1)])

    def test_supplementary_routes_survive_a_crowded_initial_pool(self):
        variants = ("蓝图制作", "帆布支架", "展台摆件")
        extra = [self.save(label + "供货安排。") for label in variants]
        for i in range(105):
            self.save(f"山谷展品登记表第{i}份。")
        self.store.encoder = None
        q = self.query.model_copy(update=dict(query="山谷展品登记表"))
        selected = self.refs(query=q, probes=variants, scoped_rerank=True, limit=4)
        self.assertTrue({(n["id"], 1) for n in extra}.issubset(selected))
        self.assertNotIn(selected[0][0], {n["id"] for n in extra})

    def test_supplementary_decision_fields_apply_to_seeds_and_lookups(self):
        hidden = self.save("云峰票务。")
        visible = self.save("云峰场次。")
        with self.store.db(True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS r02_fields(
                note TEXT, revision INTEGER, event TEXT, payload TEXT, verified INTEGER)""")
            db.execute("INSERT INTO r02_fields VALUES(?,1,'test',?,1)",
                       (hidden["id"], '{"detail":{"restriction":"仅供本人"}}'))
        q = self.query.model_copy(update=dict(query="云峰"))
        self.assertEqual(self.refs(hidden, query=q, probes=("票务",), scoped_rerank=True),
                         [(visible["id"], 1)])

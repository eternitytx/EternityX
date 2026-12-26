"""No external model, network, user data or running service required."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pydantic import ValidationError

import agent_ask as ask
from memory import Store
from test_store import Stub


class AskTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root, Stub())
        self.studio = self.actor("a", access="studio")
        self.reader = self.actor("a")
        self.bob = self.actor("b", access="studio")

    def actor(self, owner, project="space", access="read", private=True):
        return self.store.auth(self.store.issue(owner, project, "Fixture", access, private))

    def save(self, title, body, actor=None, **kw):
        return self.store.save(actor or self.studio, dict(title=title, body=body, **kw))

    def project(self, title, body, stage="tested", evidence="隔离检查通过",
                topic="青枫", branch="", certainty="reported", **kw):
        return self.save(title, body, record=dict(topic=topic, branch=branch, stage=stage,
                         evidence=evidence, certainty=certainty), **kw)

    def ask(self, query, actor=None, **kw):
        result = ask.collect(self.store, actor or self.reader, ask.Request(query=query, **kw))
        self.assertEqual(set(result), {"answer", "sources", "steps", "needs_review"})
        self.assertLessEqual(len(result["steps"]), 3)
        self.assertLessEqual(len(result["sources"]), kw.get("limit", 6))
        for i, source in enumerate(result["sources"], 1):
            self.assertEqual(set(source), {"id", "revision", "title", "excerpt", "client",
                                          "scope", "kind", "topic", "branch", "stage"})
            self.assertIn(f"[{i}]", result["answer"])
            self.assertIn(source["excerpt"], result["answer"])
        return result

    def test_request_strict(self):
        self.assertEqual(ask.Request(query="短问").model_dump(),
                         dict(query="短问", topic="", branch="", limit=6))
        for invalid in (dict(query="  短 "), dict(query=" "), dict(query="字" * 401),
                        dict(query=False), dict(limit=True), dict(limit="2"), dict(limit=9),
                        dict(limit=0), dict(owner="b"), dict(model="cloud"),
                        dict(branch="work"), dict(topic=" ", branch="work"),
                        dict(topic="青枫\n"), dict(branch=None)):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                ask.Request(**dict(dict(query="问题"), **invalid))

    def test_acl_and_visibility(self):
        private = self.save("复盘样本", "复盘样本仅本人")
        shared = self.save("复盘样本二", "复盘样本公开", self.bob, scope="shared")
        self.save("复盘样本三", "其他人私有", self.bob)
        self.save("复盘样本四", "跨空间共享", self.actor("a", "other", "studio"), scope="shared")
        self.save("复盘样本五", "草稿", status="draft")
        self.save("复盘样本六", "归档", status="archived")
        for access in ("read", "write", "studio"):
            data = self.ask("复盘样本", self.actor("a", access=access))
            self.assertEqual({s["id"] for s in data["sources"]}, {private["id"], shared["id"]})
        for access in ("read", "studio"):
            restricted = self.actor("a", access=access, private=False)
            self.assertEqual([s["id"] for s in self.ask("复盘样本", restricted)["sources"]], [shared["id"]])
            with self.assertRaises(PermissionError):
                self.ask("复盘样本", restricted, topic="青枫")
        with self.assertRaises(PermissionError):
            self.ask("复盘样本", dict(self.reader, access="ticket"))

    def test_no_write_no_raw_query_and_no_network(self):
        self.save("排班冲突", "先核对组别。")
        self.save("排班冲突处理", "复核日期。")
        query = "请问排班冲突怎么处理？"
        before = {p.name: p.read_bytes() for p in self.root.glob("*.sqlite")}
        with patch("socket.socket", side_effect=AssertionError), \
             patch.object(self.store, "search", side_effect=AssertionError), \
             patch.object(self.store.encoder, "encode", wraps=self.store.encoder.encode) as encode, \
             patch.object(ask.ranking, "rank", wraps=ask.ranking.rank) as rank:
            result = self.ask(query)
        self.assertEqual(len(result["sources"]), 2)
        self.assertEqual(encode.call_count, 1)
        self.assertEqual(rank.call_count, 1)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.glob("*.sqlite")})
        self.assertNotIn(query, str(result))

    def test_strict_branch_and_evidence(self):
        good = self.project("隔离测试", "验证完成", evidence="来自 run-42 的测试")
        self.project("别处", "测试", evidence="run-42", branch="work")
        self.project("相似编号", "测试", evidence="run-420")
        self.project("其他人", "测试", evidence="run-42", actor=self.bob)
        self.project("其他主题", "测试", evidence="run-42", topic="青枫二")
        self.save("普通", "run-42")
        self.assertFalse(self.ask("run-42", limit=1)["sources"])
        self.assertFalse(self.ask("run-42", topic="青枫", branch="Work")["sources"])
        data = self.ask("ＲＵＮ-42", topic="青枫")
        self.assertEqual([s["id"] for s in data["sources"]], [good["id"]])
        self.assertEqual(data["sources"][0]["excerpt"], "来自 run-42 的测试")
        self.assertEqual(data["sources"][0]["stage"], "tested")

    def test_status_never_infers_release(self):
        self.project("部署计划", "计划下周部署", "proposed", "")
        self.project("接口验证", "测试通过", certainty="confirmed")
        self.project("另一个分支", "凌晨发布", "released", branch="work")
        data = self.ask("青枫上线了吗？", topic="青枫")
        self.assertTrue(data["needs_review"])
        self.assertIn("未找到", data["answer"])
        self.assertIn("计划下周部署", data["answer"])
        self.assertIn("未找到对应的发布记录", data["answer"])
        self.assertEqual({s["stage"] for s in data["sources"]}, {"proposed", "tested"})
        release = self.project("发布", "部署完成", "released", "发布回执 run-59", certainty="confirmed")
        data = self.ask("现在是否已经上线？", topic="青枫", limit=1)
        self.assertEqual(data["sources"][0]["id"], release["id"])
        self.assertIn("发布回执 run-59", data["answer"])
        self.assertFalse(data["needs_review"])
        self.assertTrue(self.ask("项目进度如何", topic="青枫")["sources"])

    def test_timing_quotes_an_arrangement_without_certifying_completion(self):
        note = self.save("例行安排", "青藤项目改到每周四下午 3 点验收。周三核对清单。")
        self.save("另一空间", "青藤项目安排在周日验收。", self.actor("a", "else", "studio"))
        for query in ("青藤项目何时验收？", "青藤项目什么时候验收？"):
            answer = self.ask(query)
            self.assertEqual([s["id"] for s in answer["sources"]], [note["id"]])
            self.assertTrue(answer["needs_review"])
            self.assertIn("每周四下午 3 点验收」[1]", answer["answer"].splitlines()[0])
            self.assertIn("无法确认已完成验收", answer["answer"])
        for query in ("青藤项目是否已验收？", "青藤项目是否已完成验收？"):
            status = self.ask(query)
            self.assertTrue(status["answer"].startswith("当前引用无法确认已完成验收"))

    def test_schedule_requires_the_same_milestone_and_an_uncancelled_time(self):
        self.save("青藤项目", "每周三安排测试。验收时间待定。")
        self.save("青藤项目验收", "原定周一验收，现已取消。")
        answer = self.ask("青藤项目何时验收？")
        self.assertNotIn("排期原文", answer["answer"])
        self.assertTrue(answer["needs_review"])
        self.project("发版节奏", "预计周三上线。", "proposed", "", branch="alpha")
        result = self.ask("青枫何时上线？", topic="青枫", branch="alpha")
        self.assertIn("发布排期原文", result["answer"])
        self.assertFalse(self.ask("青枫何时上线？", topic="青枫", branch="beta")["sources"])

    def test_studio_starters_filter_by_visible_category_and_scope(self):
        def note(body, **kw):
            return self.project("项目摘录", body, "unknown", "", topic="星云", **kw)

        todo = note("待办：补齐验收清单。")
        scope = note("交付范围：本期仅提供离线地图。")
        decision = self.project("取舍", "先做本地版。", "decided", "优先离线。", topic="星云")
        note("还有三份无关资料，交付已经完成。")
        note("暂无待办，尚未决定。")
        note("待办：其他分支。", branch="beta")
        note("待办：其他人。", actor=self.bob)
        self.project("其他项目", "待办：补齐另一份清单。", "unknown", "")
        for q, expected in (("还有哪些待办？", todo), ("最近有哪些决定？", decision),
                            ("上次约定的交付范围是什么？", scope)):
            for depth in ("fast", "auto", "explore"):
                data = self.ask("星云" + q, topic="星云", depth=depth)
                self.assertEqual([s["id"] for s in data["sources"]], [expected["id"]])
                self.assertNotIn("实现记录", data["answer"])
            self.assertFalse(self.ask(q)["sources"])
            self.assertFalse(self.ask("不存在的库存" + q, topic="星云")["sources"])
        self.assertFalse(self.ask("星云还有哪些待办？")["sources"])
        self.assertFalse(self.ask("最近有哪些决定？", topic="星云", branch="beta")["sources"])

    def test_confirmed_milestone_checks_what_the_receipt_actually_says(self):
        for branch, text in (("plan", "计划周五验收"), ("denied", "周五验收未通过"),
                             ("cancelled", "计划周五验收，后来取消。"),
                             ("mixed", "计划周五验收，实际周六已通过验收。"),
                             ("done", "周五已按计划完成验收，尚未上线。")):
            self.project("日期", text, "accepted", text, branch=branch, certainty="confirmed")
            for query in ("青枫何时验收？", "青枫是否已完成验收？"):
                with self.subTest(branch=branch, query=query):
                    result = self.ask(query, topic="青枫", branch=branch)
                    done = branch in ("done", "mixed")
                    self.assertEqual(result["needs_review"], not done)
                    self.assertEqual(result["sources"][0]["stage"], "accepted" if done else "unknown")
                    self.assertEqual("本人确认" in result["answer"], done)
                    self.assertEqual("排期原文" in result["answer"], branch == "plan")
                    if branch == "plan":
                        self.assertIn("无法确认已完成验收", result["answer"])

    def test_confirmed_label_cannot_supply_an_action_or_change_its_object(self):
        for branch, stage, question, evidence in (
                ("report", "accepted", "验收通过了吗？", "验收报告已完成，客户还没来看。"),
                ("object", "accepted", "验收通过了吗？", "周五已完成验收材料。"),
                ("missing", "accepted", "验收通过了吗？", "客户已签字。工作已完成。"),
                ("receipt", "accepted", "验收通过了吗？", "验收回执 run-55"),
                ("release", "released", "上线了吗？", "上线申请已通过。"),
                ("test", "tested", "测试通过了吗？", "测试用例已完成。"),
                ("delivery", "implemented", "交付了吗？", "已完成交付清单。")):
            with self.subTest(stage=stage, evidence=evidence):
                self.project("记录", evidence, stage, evidence, branch=branch, certainty="confirmed")
                answer = self.ask(question, topic="青枫", branch=branch)
                self.assertTrue(answer["needs_review"])
                self.assertEqual(answer["sources"][0]["stage"], "unknown")
                self.assertNotIn("本人确认", answer["answer"])
                self.assertNotIn("排期原文", answer["answer"])

    def test_milestone_results_stay_with_their_subject_and_visible_clause(self):
        receipt = "一期验收报告周五下午三点已完成。二期验收已经通过。"
        self.project("验收", receipt, "accepted", receipt, certainty="confirmed")
        for query in ("一期验收通过了吗？", "一期几点验收？"):
            with self.subTest(query=query):
                answer = self.ask(query, topic="青枫")
                self.assertTrue(answer["needs_review"])
                self.assertNotIn("本人确认", answer["answer"])
                self.assertNotIn("排期原文", answer["answer"])
        result = self.ask("二期验收通过了吗？", topic="青枫")
        self.assertFalse(result["needs_review"])
        self.assertEqual(result["sources"][0]["stage"], "accepted")

    def test_quoted_claim_requires_a_visible_predicate_and_same_version(self):
        proof = "v2.1 验收已按计划完成。"
        quote = "v2.1 验收资料已完成。"
        full = proof + quote
        hidden = ask.assess("accepted", "accepted", "confirmed", quote, full, full)
        self.assertEqual(hidden, ("unknown", None, "uncertain"))
        for version, result in (("v2.1", "conflict"), ("v2.2", "actual")):
            with self.subTest(version=version):
                correction = version + " 验收未通过。"
                stage, _, claim = ask.assess("accepted", "accepted", "confirmed", proof, proof, correction)
                self.assertEqual(claim, result)
                self.assertEqual(stage, "accepted" if result == "actual" else "unknown")

    def test_body_must_support_the_identified_receipt_for_the_same_event(self):
        for branch, body in (("empty", "收到材料。"), ("other", "二期验收通过。"),
                             ("same", "一期验收通过。")):
            self.project("回执", body, "accepted", "一期验收回执 run-53", branch=branch, certainty="confirmed")
            with self.subTest(branch=branch):
                answer = self.ask("一期验收通过了吗？", topic="青枫", branch=branch)
                self.assertEqual(answer["needs_review"], branch != "same")
                self.assertEqual(answer["sources"][0]["stage"], "accepted" if branch == "same" else "unknown")

    def test_topic_is_a_scope_not_a_question_constraint(self):
        for topic in ("预算管理", "昨日票价", "2026-08-01 办公地点", "几点上线"):
            todo = self.project("登记", "待办：联系设计师。", "unknown", "", topic=topic)
            self.project("范围", "交付范围：图册。", "unknown", "", topic=topic)
            for prefix in ("", topic):
                with self.subTest(topic=topic, prefix=prefix):
                    data = self.ask(prefix + "还有哪些待办？", topic=topic)
                    self.assertEqual([s["id"] for s in data["sources"]], [todo["id"]])
                    self.assertFalse(self.ask(prefix + "几点还有哪些待办？", topic=topic)["sources"])
        self.project("报价", "待办：核实设备预算 300 元。", "unknown", "", topic="预算管理")
        for prefix in ("", "预算管理"):
            data = self.ask(prefix + "预算还有哪些待办？", topic="预算管理")
            self.assertEqual([s["title"] for s in data["sources"]], ["报价"])
            self.assertFalse(self.ask(prefix + "2026-08-02 还有哪些待办？", topic="预算管理")["sources"])

    def test_future_time_and_denials_override_the_milestone_label(self):
        for branch, text, planned in (("implicit", "明天下午三点验收。", True),
                                      ("future", "下周三下午三点完成验收。", True),
                                      ("cancel", "明天下午三点验收，现已撤销。", False),
                                      ("revoked", "乙已通过验收。随后验收结论被撤销。", False),
                                      ("denial", "验收没过。", False),
                                      ("other", "周五测试已通过。", False)):
            self.project("回访", text, "accepted", text, branch=branch, certainty="confirmed")
            for query in (("几点验收？", "验收完成了吗？") if planned else ("验收完成了吗？",)):
                with self.subTest(branch=branch, query=query):
                    data = self.ask(query, topic="青枫", branch=branch)
                    self.assertTrue(data["needs_review"])
                    self.assertEqual(data["sources"][0]["stage"], "unknown")
                    self.assertNotIn("本人确认", data["answer"])
                    self.assertEqual("排期原文" in data["answer"], planned)

        text = "计划周三下午三点验收。实际周四已通过验收。"
        self.project("复核", text, "accepted", text, branch="split", certainty="confirmed")
        clock = self.ask("几点验收？", topic="青枫", branch="split")
        self.assertTrue(clock["needs_review"])
        self.assertEqual(clock["sources"][0]["stage"], "unknown")
        self.assertFalse(self.ask("哪天验收？", topic="青枫", branch="split")["needs_review"])

    def test_typed_question_can_start_with_the_selected_topic(self):
        self.project("开支", "预算 300 元。", "unknown", "", topic="预算")
        self.project("其他", "仅供参考。", "unknown", "", topic="预算")
        data = self.ask("预算是多少？", topic="预算")
        self.assertEqual([s["title"] for s in data["sources"]], ["开支"])
        text = "验收没通过。"
        self.project("结果", text, "accepted", text, topic="验收", certainty="confirmed")
        result = self.ask("验收通过了吗？", topic="验收")
        self.assertTrue(result["needs_review"])
        self.assertIn("否定", result["answer"])
        self.assertNotIn("本人确认", result["answer"])

    def test_timing_conflict_precedes_latest_and_limits(self):
        earlier = "一期验收已于周三下午三点通过。"
        for branch, denial in (("short", "一期验收未通过。"), ("clock", "一期验收周三下午三点未通过。")):
            with patch("memory.stamp", side_effect=["2026-01-01", "2026-01-02"]):
                for title, text in (("初稿", earlier), ("复核", denial)):
                    self.project(title, text, "accepted", text, branch=branch, certainty="confirmed")
            for query in ("一期几点验收？", "最近一次几点验收？"):
                for limit in (1, 6):
                    with self.subTest(branch=branch, query=query, limit=limit):
                        data = self.ask(query, topic="青枫", branch=branch, limit=limit)
                        self.assertTrue(data["needs_review"])
                        self.assertIn("矛盾", data["answer"])
                        self.assertNotIn("本人确认", data["answer"])
                        self.assertIn(denial, data["answer"])
                        self.assertEqual(len(data["sources"]), min(limit, 2))
                        self.assertEqual({s["stage"] for s in data["sources"]}, {"unknown"})

    def test_timing_conflict_must_concern_the_same_event(self):
        earlier = "一期验收已于周三下午三点通过。"
        self.project("进展", earlier, "accepted", earlier, certainty="confirmed")
        for text in ("一期测试未通过。", "二期验收未通过。", "一期周四验收未通过。"):
            self.project("复核", text, "accepted", text, certainty="confirmed")
        for kw in (dict(branch="dev"), dict(actor=self.bob), dict(topic="白桦")):
            self.project("复核", "一期验收未通过。", "accepted", "一期验收未通过。", **kw)
        for query in ("一期几点验收？", "最近一次几点验收？"):
            data = self.ask(query, topic="青枫")
            self.assertFalse(data["needs_review"])
            self.assertEqual([s["excerpt"] for s in data["sources"]], [earlier])
            self.assertFalse(self.ask(query, topic="青枫", branch="dev")["sources"])

        for text in ("甲已于周三下午三点通过验收。", "乙未通过验收。"):
            self.project("摘录", text, "accepted", text, branch="pair", certainty="confirmed")
        result = self.ask("最近一次几点验收？", topic="青枫", branch="pair")
        self.assertFalse(result["needs_review"])
        self.assertNotIn("矛盾", result["answer"])

    def test_conflicting_receipts_survive_different_headings_and_limit(self):
        for heading, text in (("初稿", "周五已通过验收。"), ("复核", "周五未通过验收。")):
            self.project(heading, text, "accepted", text, certainty="confirmed")
        for limit in (1, 6):
            result = self.ask("青枫何时验收？", topic="青枫", limit=limit)
            self.assertEqual(len(result["sources"]), min(2, limit))
            self.assertTrue(result["needs_review"])
            self.assertIn("矛盾", result["answer"])
            self.assertNotIn("本人确认", result["answer"])
        text = "周五完成测试。验收时间待定。"
        self.project("待定", text, "accepted", text, branch="later", certainty="confirmed")
        self.assertFalse(self.ask("青枫何时验收？", topic="青枫", branch="later")["sources"])
        self.project("复核", "周五未通过验收。", "accepted", "周五验收通过。", branch="check", certainty="confirmed")
        result = self.ask("青枫何时验收？", topic="青枫", branch="check")
        self.assertTrue(result["needs_review"])
        self.assertIn("矛盾", result["answer"])
        self.assertEqual(result["sources"][0]["stage"], "unknown")

    def test_no_model_long_tail_and_stale_revisions(self):
        body = "背景。" * 450 + "旧版导出工具在右侧菜单。"
        note = self.save("使用说明", body)
        reader = Store(self.root, None)
        with patch.object(self, "store", reader):
            src = self.ask("导出工具在哪里？")["sources"][0]
            self.assertIn(src["excerpt"], body)
            self.assertIn("旧版导出工具", src["excerpt"])
            self.assertLessEqual(len(src["excerpt"]), 220)
        self.save("使用说明", "新版在工具栏", id=note["id"], revision=1)
        self.assertFalse(self.ask("导出工具")["sources"])
        self.assertEqual(self.ask("新版在工具栏")["sources"][0]["revision"], 2)
        self.save("使用说明", "新版在工具栏", id=note["id"], revision=2, status="archived")
        self.assertFalse(self.ask("新版在工具栏")["sources"])

    def test_reject_sensitive_before_encoding_and_screen_sources(self):
        with patch.object(self.store.encoder, "encode", side_effect=AssertionError):
            for query in ("口令是 fixture", "token=fixture", "a@example.invalid", "/Users/fixture/key"):
                with self.assertRaises(ValueError) as error:
                    self.ask(query)
                self.assertNotIn("fixture", str(error.exception))
            with self.assertRaises(ValueError):
                self.ask("任务报告", topic="a@example.invalid")
        self.save("故障修复", "发送至 a@example.invalid")
        self.project("故障修复", "修复完成", evidence="联系 a@example.invalid")
        self.save("https://example.invalid", "故障修复")
        self.assertFalse(self.ask("故障修复")["sources"])

    def test_low_relevance_and_bound(self):
        self.save("设备记录", "2026-12-16 排班更新")
        for query in ("2026-12-16", "排班冲突", "今天完成什么测试", "不存在的库存明细"):
            data = self.ask(query)
            self.assertTrue(data["needs_review"])
            self.assertEqual(data["sources"], [])
        for i in range(55):
            self.save(f"排班冲突{i}", f"核对记录{i}")
        with patch.object(ask.ranking, "rank", wraps=ask.ranking.rank) as rank:
            data = self.ask("排班冲突", limit=8)
            self.assertEqual(len(data["sources"]), 8)
            self.assertLessEqual(len(rank.call_args.args[1][1]), 48)

    def test_status_date_and_latest_release_evidence(self):
        with patch("memory.stamp", side_effect=["2026-01-01", "2026-01-02"]):
            old = self.project("试运行", "旧版", "released", "2026-01-01 一期回执", certainty="confirmed")
            newest = self.project("正式版", "新版", "released", "2026-01-02 二期回执")
        current = self.ask("上线了吗", topic="青枫", limit=1)
        self.assertEqual(current["sources"][0]["id"], newest["id"])
        self.assertTrue(current["needs_review"])
        past = self.ask("2026-01-01 上线了吗", topic="青枫")
        self.assertEqual([s["id"] for s in past["sources"]], [old["id"]])
        self.assertFalse(self.ask("2026-01-03 上线了吗", topic="青枫")["sources"])

    def test_conflicting_originals_are_not_resolved_by_limit(self):
        self.save("导出设置", "导出格式为表格")
        self.save("导出设置", "导出格式为纯文本")
        result = self.ask("导出设置是什么", limit=1)
        self.assertTrue(result["needs_review"])
        self.assertIn("差异", result["answer"])
        self.assertEqual(len(result["sources"]), 1)

    def test_browser_questions_retrieve_active_originals_with_and_without_vectors(self):
        from agent_browser import populate

        owner = self.store.auth(populate(self.store, "a", "dark"))
        self.save("备份报错", "只在这一次备份时断电。", owner)
        self.save("发布回执", "旧版本已经上线。", owner)
        for encoder in (self.store.encoder, None):
            with self.subTest(vector=bool(encoder)), patch.object(self.store, "encoder", encoder):
                habit = self.ask("我的备份习惯是怎样的？", owner)
                self.assertEqual([s["title"] for s in habit["sources"]], ["每周备份"])
                self.assertIn("周五备份工作资料，并在空目录验证恢复。", habit["answer"])
                plan = self.ask("最近一次上线计划是什么？", owner)
                self.assertEqual([s["title"] for s in plan["sources"]], ["上线计划"])
                self.assertIn("周五完成第一轮测试后再安排发布。", plan["answer"])
                self.assertNotIn("下周一", plan["answer"])
                self.assertEqual(plan["sources"][0]["stage"], "unknown")
                self.assertNotIn("发布记录", plan["answer"])
                self.assertTrue(plan["needs_review"])
                export = self.ask("导出功能已经上线了吗？有验收记录吗？", owner)
                self.assertEqual([s["title"] for s in export["sources"]], ["导出功能核验"])
                self.assertIn("没有发布证据", export["answer"])
                self.assertIn("未找到对应的发布记录、验收记录", export["answer"])
                self.assertTrue(export["needs_review"])
                for question in ("我的阅读习惯是怎样的？", "最近一次库存盘点上线计划是什么？",
                                 "2026-01-05 的上线计划是什么？"):
                    self.assertFalse(self.ask(question, owner)["sources"])

    def test_plan_is_scoped_before_latest_selection(self):
        with patch("memory.stamp", side_effect=["2026-01-01", "2026-01-02", "2026-01-03"]):
            self.project("上线计划", "旧安排", "proposed", "")
            recent = self.project("发布安排", "待评估", "proposed", "")
            self.project("上线计划", "其他分支", "proposed", "", branch="dev")
        query = "最近一次上线计划是什么？"
        self.assertFalse(self.ask(query)["sources"])
        self.assertEqual([s["id"] for s in self.ask(query, topic="青枫")["sources"]], [recent["id"]])
        self.assertFalse(self.ask(query, topic="青枫", branch="Dev")["sources"])
        self.assertFalse(self.ask(query, topic="青枫二")["sources"])

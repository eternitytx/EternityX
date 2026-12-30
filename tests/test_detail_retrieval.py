"""Short, independent examples for detail ranking and evidence boundaries."""
import ask_routes
import automatic
import ranking
from test_retrieval_v2 import RetrievalFixture


class DetailRetrieval(RetrievalFixture):
    def test_field_must_keep_its_own_value_and_unit(self):
        check = ask_routes.constraints("装订时 depth 为 7 是否合适")
        self.assertTrue(check("校对 depth=7 后复核。"))
        for wrong in ("depth=70", "depth=7.5", "depth=3，span=7", "maxdepth=7"):
            self.assertFalse(check(wrong))
        count = ask_routes.constraints("每组几个人")
        self.assertFalse(count("每组轮流值日。"))
        self.assertTrue(count("每组有三个人。"))
        self.assertIsNone(ask_routes.constraints("用哪几个图形表示状态"))
        self.assertFalse(ask_routes.negative_request("这批标签要不要复印"))
        self.assertTrue(ask_routes.negative_request("要不要说明不得复制的原因"))

    def test_bound_value_wins_over_colliding_headings(self):
        q = "封装压力表 mode 为 7 时应怎样确认"
        for i in range(9):
            self.save(q + str(i), "封装压力表 mode=3，slot=7 后登记。")
        expected = self.save("仪表手册", "封装压力表 mode=7 时应核对封条。")
        self.assertEqual(self.store.search(self.codex, q, 1)[0]["id"], expected["id"])
        self.assertEqual([x["id"] for x in self.store.context(self.hermes, q)["items"]], [expected["id"]])

    def test_rare_detail_and_complete_passage_not_topic_frequency(self):
        for i in range(10):
            self.save("仓库点收", "仓库点收单须按规定归档，每组轮值。" + str(i))
        detail = "热敏纸一旦受潮，应在当日复印留存。"
        note = self.save("码头登记", "仓库点收单核对标记。" * 85 + detail, kind="preference")
        q = "仓库点收时热敏纸受潮怎么处理"
        self.assertEqual(self.store.search(self.codex, q, 1)[0]["id"], note["id"])
        item, = self.store.context(self.hermes, q, 1)["items"]
        self.assertIn(detail, item["content"])
        self.assertIn(item["content"].strip("…"), note["body"])
        self.assertLessEqual(len(item["content"]), 500)

    def test_policy_is_not_an_unverified_claim(self):
        rule = "印章复核；未确认的申请不得放行。"
        self.assertFalse(automatic._uncertain(rule))
        self.assertTrue(automatic._uncertain(rule + "未确认，负责人是高明。"))
        self.assertTrue(automatic._uncertain("尚未核实，人员已经到齐。"))
        self.save("印章复核", rule)
        hit, = self.store.context(self.codex, "印章复核")["items"]
        self.assertEqual(hit["content"], rule)

    def test_condition_cannot_be_borrowed_from_a_different_product(self):
        query = "松林 Oak 设备如果主设备不可用，可以切换到 Lark 吗？"
        title = "松林 Oak 设备"
        rule = "- 松林 Oak 设备禁止切换到 Lark。"
        condition = "- 松林 Oak 主设备离线会标注为不可用。"
        g = automatic.ContextGate(None, query, {})
        self.assertFalse(g._supported_entry(title, rule + "\n" + condition.replace("Oak", "Elm"), complete=True))
        self.assertFalse(g._supported_entry(title, rule.replace("禁止", "允许") + "\n" + condition, complete=True))
        self.assertFalse(g._supported_entry(title, rule + "\n" + condition))
        self.assertTrue(g._supported_entry(title, rule + "\n" + condition, complete=True))

    def test_no_cross_row_counts_or_missing_qualifier(self):
        demand = "海风展览馆的灯具维护规范是什么"
        g = automatic.ContextGate(None, demand, {})
        self.assertTrue(g.qualifier)
        self.assertFalse(g.qualifier & ask_routes.signals("灯具维护规范请查看附件"))
        self.assertFalse(automatic._qualified_subject("下一次怎么安排"))
        self.assertFalse(ranking.assignments("条目编号 7，另一组 mode 未知"))

    def test_two_distinct_checks_before_repeating_one_field(self):
        details = ranking._Details("舱门档位 latch=9", {"舱门", "档位", "latch", "9"}, None)
        for uid, body in (("a", "latch=9"), ("b", "latch=9"),
                          ("c", "latch=9 且 sealed=true"), ("d", "latch=9\nport=2")):
            details.add(uid, "", body, ranking.terms(body))
        order = [(.9, uid, .72, True, 0) for uid in "abdc"]
        self.assertEqual([row[1] for row in details.witnesses(order)], list("acbd"))
        self.assertEqual(ranking.assignments("ratio=2.25，sealed=false"),
                         {("ratio", "2.25"), ("sealed", "false")})

    def test_names_and_counts_are_distinct(self):
        self.assertFalse(automatic._qualified_subject("三组照片的来源有什么区别"))
        spelling = ask_routes.constraints("线路用哪几个字母做简称")
        self.assertTrue(spelling("简称为 AB。"))
        self.assertFalse(spelling("线路共三条，按颜色分类。"))

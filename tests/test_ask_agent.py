"""Authenticated Studio requests with synthetic content and deterministic model decisions."""
import json
from unittest import TestCase
from unittest.mock import patch

import agent_models as models
import agent_policy
import ask_candidates
import test_agent_pipeline as pipeline
import test_ask_inference as previous


class Investigation(TestCase):
    for name in ("setUp", "respond", "post", "note", "desk", "record", "reply"):
        locals()[name] = getattr(previous.StudioAsk, name)

    def investigate(self, replies, status=200, *, rounds=4, **extra):
        with self.s.db(True) as db:
            limits = agent_policy.Limits(rounds=rounds, task_tokens=50000)
            db.execute("INSERT OR REPLACE INTO agent_settings VALUES(?,?,?,'test')",
                       (*self.identity, limits.model_dump_json()))
        self.sent = []

        def dispatch(model, message, check, *, timeout):
            check()
            body = json.loads(message["text"])
            self.sent.append(body)
            answer = next(script)
            if isinstance(answer, Exception):
                raise answer
            return models.Reply(answer(body) if callable(answer) else answer, pipeline.USAGE, model.model)

        script = iter(replies)
        self.lan.side_effect = dispatch
        return self.desk("semantic", status, **dict(self.request, agent=True, **extra))

    @staticmethod
    def found(data, action="answer", probes=()):
        return dict(action=action, probes=list(probes), conflict=False, intent="pending",
                    findings=[dict(source=s["source"], role="open") for s in data["sources"]])

    def test_verbatim_boundary_and_protected_sources(self):
        phrase = "字幕组还等我补交剧照授权书。"
        text = "剧场已经清点桌椅。" * 260 + phrase
        visible = self.record(text)
        blocked = self.record("另一份保密草图。")
        self.post("private", note=blocked["id"], revision=1, enabled=True)
        self.record("仅供本人，舞台细节。")
        self.record("东门的备用车票。", branch="东区")
        result = self.investigate([dict(breadth="focused", probes=["剧照授权书"]), self.found])
        self.assertEqual(self.sent[0], {"question": self.request["query"]})
        self.assertIn(phrase, result["answer"])
        self.assertTrue(result["needs_review"])
        self.assertTrue(all(x["id"] == visible["id"] and x["excerpt"] in text for x in result["sources"]))
        wire = json.dumps(self.sent, ensure_ascii=False)
        for withheld in (visible["id"], "保密草图", "舞台细节", "备用车票", "西区"):
            self.assertNotIn(withheld, wire)
        self.assertFalse(self.model.called)

    def test_autonomous_second_search_expands_and_rechecks(self):
        a, b = self.record("摄影底片还没交。"), self.record("洗印室等我送包装盒。")
        def find(*args, probes, limit, **kwargs):
            if "洗印室" in probes:
                self.assertEqual(limit, 24)
                return [(a["id"], 1), (b["id"], 1)]
            return [(a["id"], 1)]
        with patch.object(ask_candidates, "candidate_refs", side_effect=find):
            result = self.investigate([dict(breadth="focused", probes=[]),
                lambda d: self.found(d, "search", ["洗印室"]), self.found])
        self.assertEqual(len(self.sent), 3)
        self.assertIn("包装盒", result["answer"])
        self.assertFalse(self.model.called)

    def test_one_round_and_incomplete_or_repeated_probe_stop(self):
        self.record("值班员在等我交付名单。")
        query = lambda d: self.found(d, "search", ["交接安排"])
        for count, script in ((1, [query]), (4, [dict(breadth="focused", probes=[]), query])):
            result = self.investigate(script, rounds=count)
            self.assertTrue(result["needs_review"])
            self.assertEqual(len(self.sent), len(script))
        self.assertFalse(self.model.called)

    def test_midflight_revision_and_invalid_response(self):
        row = self.record("安保还需要备用对讲机。")
        def changed(d):
            self.record("已领走。", id=row["id"], revision=1)
            return self.found(d)
        self.investigate([changed], 409, rounds=1)
        for item in (dict(action="answer"), models.CallError("timeout")):
            result = self.investigate([item], rounds=1)
            self.assertIn("保留本地结果", result["steps"][-1])
        self.assertFalse(self.model.called)

    def test_complex_vote_alone_does_not_grant_cloud(self):
        self.record("道具组还在等签字。")
        script = [dict(breadth="balanced", probes=[]), lambda d: self.found(d, "escalate")]
        first = self.investigate(script)
        self.assertTrue(first["needs_review"])
        self.assertIn("未发云", first["steps"][-1])
        self.assertFalse(self.model.called)
        options = self.desk("automation", enabled=False, cloud=True)["ask_models"]
        target = options["advanced"]["target"]
        self.desk("semantic", 400, **dict(self.request, escalation=target))
        self.model.side_effect = [models.Reply(dict(intent="pending", conflict=False,
            findings=[dict(source=1, role="open")]), pipeline.USAGE, models.VERSIONS["astra"][0])]
        result = self.investigate(script, escalation=target)
        self.assertTrue(result["steps"][-1].startswith("astra · ok"))
        self.assertEqual(self.model.call_count, 1)
        source = json.loads(self.model.call_args.args[2]["text"])["sources"][0]
        self.assertEqual(set(source), {"source", "title", "body"})

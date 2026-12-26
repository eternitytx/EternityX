"""Offline, synthetic, through Studio's authenticated entrypoint."""

import json
from unittest import TestCase
from unittest.mock import patch

import agent_models as models
import ask_judgment
import ask_lan
from model_gateway import Connection
import test_agent_pipeline as pipeline
import test_keeper


class StudioAsk(TestCase):
    respond = pipeline.Pipeline.respond
    post = pipeline.Pipeline.post
    note = pipeline.Pipeline.note
    desk = test_keeper.Keeper.desk

    def setUp(self):
        pipeline.Pipeline.setUp(self)
        self.slot = "lan-" + "a" * 32
        self.route = Connection("http://127.0.0.1:18000/v1/chat/completions", "test-middle",
                                self.slot, self.identity, "flash", "")
        self.profile = self.enterContext(patch.object(ask_lan, "selected", return_value=self.route))
        self.lan = self.enterContext(patch.object(ask_lan, "send", side_effect=self.reply))
        self.request = dict(query="展馆的事情还有什么没办？", topic="展馆", branch="西区",
                            target=self.slot, consent=True)

    def record(self, text, branch="西区", **kw):
        return self.note(text, "交接", record=dict(topic="展馆", branch=branch), **kw)

    def reply(self, model, msg, check):
        check()
        data = json.loads(msg["text"])
        self.assertEqual(set(data), {"question", "sources"})
        self.assertEqual([s["body"] for s in data["sources"]], ["场务在等临时通行条。"])
        return models.Reply(dict(intent="pending", conflict=False,
                                 findings=[dict(source=1, role="open")]), pipeline.USAGE, model.model)

    def test_explicit_one_shot_separate_from_local_cloud_and_other_owners(self):
        visible = self.record("场务在等临时通行条。")
        secret = self.record("内部安排明细。")
        self.post("private", note=secret["id"], revision=1, enabled=True)
        self.record("仅供本人，排练另约时间。")
        self.record("另一个分区的物料。", branch="东区")
        other = self.s.auth(self.s.issue("B", "one", "Studio", "studio", True))
        self.record("其他成员的通行证。", actor=other)
        self.record("尚未生效。", status="draft")
        opts = self.desk("overview")["ask_models"]
        self.assertEqual(set(opts), {"middle"})
        self.assertNotIn("127.0.0.1", json.dumps(opts))
        self.assertEqual(self.http.post("/v1/ask", json={"query": "展馆的安排"}).status_code, 200)
        for update in (dict(consent=False), dict(depth="fast"), dict(notes=[visible["id"]])):
            self.desk("semantic", 400, **{**self.request, **update})
        self.desk("semantic", 403, **dict(self.request, target="lan-" + "b" * 32))
        self.assertFalse(self.lan.called)
        answer = self.desk("semantic", **self.request)
        self.assertEqual([s["id"] for s in answer["sources"]], [visible["id"]])
        self.assertIn(visible["body"], answer["answer"])
        self.assertEqual(self.lan.call_count, 1)
        self.assertFalse(self.model.called)
        row, = self.desk("usage.report")["rows"]
        self.assertEqual((row["model"], row["goal"]), ("test-middle", "局域网问记忆"))
        self.assertNotIn(visible["body"], json.dumps(self.desk("overview"), ensure_ascii=False))

    def test_revoked_during_inference_no_stale_answer(self):
        note = self.record("场务在等临时通行条。")

        def revoke(*args):
            reply = self.reply(*args)
            self.record("已取回。", id=note["id"], revision=1)
            return reply

        self.lan.side_effect = revoke
        self.desk("semantic", 409, **self.request)
        self.assertEqual(self.desk("usage.report")["rows"][0]["calls"], 1)
        self.assertFalse(self.model.called)

    def test_invalid_reply_or_timeout_never_escalates(self):
        self.record("场务在等临时通行条。")
        self.lan.side_effect = [models.CallError("timeout"),
            models.Reply(dict(intent="pending", conflict=False, findings=[dict(source=2, role="open")]),
                         pipeline.USAGE, self.route.model)]
        for code in ("timeout", "invalid"):
            data = self.desk("semantic", **self.request)
            self.assertTrue(any(f"lan · {code} ·" in s for s in data["steps"]))
            self.assertIn("保留本地结果", data["steps"][-1])
        self.assertEqual(self.lan.call_count, 2)
        self.assertFalse(self.model.called)

    def test_separate_astra_choice_and_revocation(self):
        self.record("展馆的事情还没办，等候签字。")
        choices = self.desk("automation", enabled=False, cloud=True)["ask_models"]
        fields = dict(self.request, target=choices["advanced"]["target"])
        self.model.side_effect = [models.Reply(dict(intent="pending", conflict=False,
            findings=[dict(source=1, role="open")]), pipeline.USAGE, models.VERSIONS["astra"][0])]
        data = self.desk("semantic", **fields)
        self.assertTrue(any(s.startswith("astra · ok ·") for s in data["steps"]))
        self.assertEqual(self.model.call_args.args[0], "astra")
        self.desk("automation", enabled=False, cloud=False)
        self.desk("semantic", 403, **fields)
        self.assertEqual(self.model.call_count, 1)
        self.assertFalse(self.lan.called)


class Verdict(TestCase):
    def test_no_hidden_conflict_or_invented_quote(self):
        notes = [dict(id=str(i), revision=3, body=body, title="会议", kind="fact",
                      client="test", record=None) for i, body in enumerate(("现场准许启用。", "没有获准启用。"))]
        data = dict(intent="status", conflict=False,
                    findings=[dict(source=1, role="positive"), dict(source=2, role="irrelevant")])
        result = ask_judgment.compose(data, notes, 1, observations={("1", 3): "conflict"})
        self.assertTrue(result["needs_review"])
        self.assertNotIn("原文支持", result["answer"])
        self.assertEqual(len(result["sources"]), 1)
        for bad in (dict(source=1, role="negative"), dict(source=2, role="open", quote="虚构"),
                    dict(source=True, role="negative")):
            with self.assertRaises(ValueError):
                ask_judgment.compose(dict(data, findings=[data["findings"][0], bad]), notes, 1)

    def test_model_can_resolve_local_abstention_but_not_override_counterevidence(self):
        from ask_facts import _identity, _same_event
        subject = _identity("tested", "库房 拉闸测试")
        self.assertTrue(_same_event(subject, _identity("tested", "库房拉闸测试")))
        self.assertFalse(_same_event(subject, _identity("tested", "厂房 拉闸测试")))
        note = dict(id="x", revision=1, title="复核", body="库房拉闸测试已完成。",
                    kind="fact", client="test", record=None)
        data = dict(intent="status", conflict=False, findings=[dict(source=1, role="positive")])
        for claim in ("uncertain", "planned", "negative", "conflict"):
            result = ask_judgment.compose(data, [note], 1, observations={("x", 1): claim})
            self.assertEqual(result["needs_review"], claim != "uncertain")

    def test_reject_nonlocal_or_mutable_destinations(self):
        for url in ("http://10.1.2.3:1234/v1", "https://example.org:1234/v1",
                    "http://127.0.0.1:1234/v1?forward=1", "http://169.254.1.2:1234/v1"):
            with self.assertRaises(ValueError):
                ask_lan.endpoint(url)

"""Synthetic ASGI reads with the actual signed-turn, policy, ledger and LAN dispatch checks."""

from contextlib import nullcontext
from io import BytesIO
import json
from pathlib import Path
import runpy
import secrets
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import numpy as np

import agent_models
import agent_policy
import ask_lan
import automatic_lookup
from adapters.eternityx import activity
from eternityx import app_for
import lan_control
import learn_store
import lookup_plan
import lookup_policy
import model_gateway
import retrieval_feedback
from test_agent_pipeline import PROVIDERS, USAGE
import test_automation_control
import test_bridge_branch
import test_bridge_hermes_checkout


QUERY = "之前青枫项目的试运行位置是哪里？"
STRONG = "之前青枫项目试运行位置是哪台机器？"


class LanRecall(unittest.TestCase):
    def setUp(self):
        lab = test_automation_control.SpaceControl()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        self.who, self.store = lab.who, lab.store
        self.http = TestClient(app_for(self.store, 19741, agent_providers=PROVIDERS))
        self.addCleanup(self.http.close)
        lab.queue = self.queue = self.store._catalog_queue
        self.keys = dict(codex=lab.writer_key,
                         hermes=self.store.issue("a", "lab", "hermes", "write", True, network=True))
        proofs = dict(codex=lab.proof, hermes=secrets.token_hex(32))
        self.clients = {k: SimpleNamespace(learning=True, learning_proof=v, scope=k) for k, v in proofs.items()}
        with self.store.db(True) as db:
            uid = self.store.auth(self.keys["hermes"])["id"]
            learn_store.bind(db, self.who, uid, True, "hermes", "Hermes fixture")
            learn_store.pin(db, self.who, uid, proofs["hermes"])
        self.store.encoder.encode = self.encode
        self.note = self.store.save(lab.admin, dict(title="青枫试运行", kind="experience", scope="private",
            body="青枫试运行位置是甲机，选择甲机是为了支持离线演示。", status="active"))
        lab.switch("managed", ["flash", "astra"])
        self.state = dict(local_ask=dict(base="https://192.168.1.1:1234/v1", plaintext=False,
            slot="lan-" + "a" * 32, model="fixture-qwen", wire="flash", account="", key="fixture-secret"))
        self.enterContext(patch.object(model_gateway, "eligible", side_effect=lambda q, w: w == self.who))
        self.enterContext(patch.object(model_gateway, "registry", side_effect=lambda *a, **kw: nullcontext(self.state)))
        with self.store.db(True) as db:
            lookup_policy.configure(db, self.queue, self.who, True)
            bound = lan_control.configure(db, self.queue, self.who, ["recall"], enable=True, expected="fixture-qwen")
            self.assertEqual(bound, {"recall": 2})
        # The host timestamp is truncated to milliseconds. Keep the synthetic
        # grant unambiguously older even if setup and signing share a clock tick.
        self.state["lan_grants"]["recall"]["issued"] -= 1
        self.queue.workers = [object()]
        self.enterContext(patch.object(self.queue.wake[True], "set", side_effect=lambda: automatic_lookup.service_one(self.queue)))
        self.cloud = self.enterContext(patch.object(agent_models, "role_complete", side_effect=AssertionError))
        self.sent = []
        self.transport = self.enterContext(patch.object(ask_lan, "send", side_effect=self.send))
        self.addCleanup(self.cloud.assert_not_called)

    @staticmethod
    def encode(text):
        vector = np.zeros(12, dtype="<f4")
        vector[:2] = (.31, np.sqrt(1 - .31**2)) if text == QUERY else (1., 0.)
        return vector

    def send(self, model, message, check, *, timeout):
        check()
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 2.25)
        self.assertEqual(set(message), {"system", "text", "brain_schema", "interactive_lookup"})
        self.sent.append(json.loads(message["text"]))
        return agent_models.Reply({"terms": ["部署环境", "试点主机"], "p": "h"}, USAGE, model.model)

    def read(self, number, query=QUERY, channel="codex", branch="", signed=True, token=None):
        body = dict(query=query, limit=4, branch=branch)
        headers = {"Authorization": "Bearer " + (token or self.keys[channel])}
        if signed:
            headers["X-EternityX-Turn"] = (activity.turn_header(self.clients[channel], (channel, "s", number), body)
                                          if signed is True else signed)
        reply = self.http.post("/v1/context", json=body, headers=headers)
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()["text"]

    def trace(self):
        with self.store.db() as db:
            return json.loads(db.execute("SELECT statistics FROM retrieval_traces ORDER BY rowid DESC LIMIT 1").fetchone()[0])

    def test_codex_hermes_and_strong_reads_without_current_cloud_credentials(self):
        self.queue.providers.clear()
        self.assertIn("甲机", self.read("first"))
        self.assertEqual(self.trace()["lookup"]["added"], 1)
        self.assertIn("甲机", self.read("strong", STRONG, "hermes"))
        plan = self.trace()["lookup"]
        self.assertEqual((plan["provider"], plan["before"], plan["probes"]), ("lan", 1, 2))
        self.assertEqual(self.sent, [{"question": QUERY}, {"question": STRONG}])
        with self.store.db() as db:
            feedback = retrieval_feedback.summary(db, self.who, [])
            self.assertEqual((feedback["lan"], feedback["flash"], feedback["astra"]), (2, 0, 0))
            self.assertEqual(feedback["known_tokens"], 2 * USAGE["total_tokens"])
            self.assertEqual(list(map(tuple, db.execute("SELECT model,status FROM agent_ledger"))),
                             [("fixture-qwen", "ok")] * 2)

    def test_desktop_hook_and_native_provider_to_asgi(self):
        def request(req, *, timeout):
            response = self.http.request(req.get_method(), req.selector, headers=req.headers, content=req.data)
            response.raise_for_status()
            return BytesIO(response.content)

        self.enterContext(patch("urllib.request.OpenerDirector.open", side_effect=request))
        desktop = test_bridge_branch.BranchBridge()
        self.addCleanup(desktop.doCleanups)
        desktop.setUp()
        options = json.loads(desktop.profile.read_text())
        options.update(token=self.keys["codex"], learning_proof=self.clients["codex"].learning_proof)
        desktop.profile.write_text(json.dumps(options))
        self.assertFalse(desktop.event("child", QUERY, is_subagent=True))
        self.assertIn("甲机", str(desktop.event("codex", QUERY)))
        self.assertEqual(self.sent, [dict(question=QUERY)])
        host = test_bridge_hermes_checkout.LocalCheckout()
        self.addCleanup(host.doCleanups)
        host.setUp()
        host.options.update(token=self.keys["hermes"], learning_proof=self.clients["hermes"].learning_proof)
        hermes = host.provider()
        hermes.on_turn_start(1, QUERY, is_bot=True)
        self.assertFalse(hermes.prefetch(QUERY))
        hermes.on_turn_start(2, QUERY)
        self.assertIn("甲机", hermes.prefetch(QUERY))
        self.assertEqual(self.sent, [dict(question=QUERY)] * 2)

    def test_unconfigured_lan_preserves_the_original_cloud_opt_in(self):
        self.state.pop("lan_grants")
        with patch.object(agent_models, "role_complete") as legacy:
            legacy.return_value = agent_models.Reply({"terms": ["青枫项目 试运行"]}, USAGE, PROVIDERS["flash"].model)
            self.assertIn("甲机", self.read("legacy"))
            self.assertEqual(legacy.call_count, 1)
            self.assertEqual(self.trace()["lookup"]["provider"], "flash")
        self.transport.assert_not_called()

    def test_sdk_restricted_signature_replay_and_tampering(self):
        path = Path(__file__).resolve().parents[1] / "plugins/hermes/etxm/connection.py"
        with patch.dict("sys.modules", {"hermes_sdk": SimpleNamespace(CliResult=object)}):
            sdk = runpy.run_path(str(path))
        grant = SimpleNamespace(proof=self.clients["hermes"].learning_proof, scope="fixture")
        signed = sdk["recall_header"](grant, "session", "turn", dict(query=QUERY, limit=4))
        self.assertNotIn(grant.proof, signed)
        self.assertNotIn("session", signed)
        self.read("branch", channel="hermes", signed=signed, branch="other")
        self.read("owner", channel="codex", signed=signed)
        self.read("query", STRONG, "hermes", signed=signed)
        self.assertFalse(self.transport.called)
        self.assertIn("甲机", self.read("ok", channel="hermes", signed=signed))
        self.read("replay", channel="hermes", signed=signed)
        self.state.pop("lan_grants")
        other = sdk["recall_header"](grant, "session", "turn2", dict(query=QUERY, limit=4))
        self.read("sdk-no-grant", channel="hermes", signed=other)
        self.assertEqual(self.transport.call_count, 1)

    def test_opt_out_chat_unsafe_branch_and_missing_grants(self):
        self.read("unsigned", signed=False)
        for i, query in enumerate(("继续青枫", "今天晚饭吃什么？", "之前青枫项目的密码是什么？",
                                    "仅限本机处理，" + QUERY, "不准调用局域网，" + QUERY, "别用 Qwen，" + QUERY,
                                    "之前哪些项目跨项目复用？", "之前青枫项目另一个分支是什么？")):
            self.read(str(i), query)
        self.read("foreign", token=self.store.issue("a", "other", "codex", "write", True))
        with self.store.db(True) as db:
            lan_control.configure(db, self.queue, self.who, ["recall"], enable=False)
        self.read("no-lan")
        with self.store.db(True) as db:
            lan_control.configure(db, self.queue, self.who, ["recall"], enable=True, expected="fixture-qwen")
            lookup_policy.configure(db, self.queue, self.who, False)
        self.read("no-recall")
        self.transport.assert_not_called()

    def test_route_revoked_at_dispatch_and_while_waiting_for_reply(self):
        def changed(model, message, check, **kw):
            self.state["lan_grants"]["recall"]["nonce"] = secrets.token_hex(16)
            return self.send(model, message, check, **kw)

        self.transport.side_effect = changed
        self.assertFalse(self.read("revoked"))
        self.assertFalse(self.sent)
        self.assertEqual(self.trace()["lookup"]["state"], "stale")

        def late(model, message, check, **kw):
            reply = self.send(model, message, check, **kw)
            with self.store.db(True) as db:
                lookup_policy.configure(db, self.queue, self.who, False)
            return reply

        self.transport.side_effect = late
        self.assertFalse(self.read("late"))
        self.assertEqual(self.trace()["lookup"]["state"], "stale")
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute("SELECT count(*),sum(total_tokens) FROM agent_ledger WHERE status!='running'").fetchone()),
                             (2, USAGE["total_tokens"]))

    def test_budget_timeout_invalid_model_and_closed_output(self):
        self.transport.side_effect = agent_models.CallError("timeout")
        self.assertIn("甲机", self.read("unavailable", STRONG))
        self.assertEqual(self.trace()["lookup"]["probes"], 0)
        self.transport.side_effect = None
        for i, reply in enumerate((agent_models.Reply({"p": "hc"}, USAGE, "other"),
                                   agent_models.Reply({"p": "e"}, USAGE, "fixture-qwen"),
                                   agent_models.Reply({"p": "hc", "text": "injected"}, USAGE, "fixture-qwen"))):
            self.transport.return_value = reply
            self.assertFalse(self.read("bad" + str(i)))
            self.assertEqual(self.trace()["lookup"]["probes"], 0)
        with self.store.db(True) as db:
            limits = agent_policy.Limits()
            limits.flash.calls = 0
            db.execute("INSERT INTO agent_settings VALUES(?,?,?,?)", (*self.who, limits.model_dump_json(), "test"))
        self.read("budget")
        self.assertEqual(self.trace()["lookup"]["state"], "budget")
        self.assertEqual(self.transport.call_count, 4)

    def test_signed_before_authorization_and_scoped_non_keyword_question(self):
        self.state["lan_grants"]["recall"]["issued"] = time.time() + 1
        self.read("too-early")
        self.transport.assert_not_called()
        q = "青枫验收在哪天？"
        self.assertFalse(lookup_plan.deep_candidate(q))
        self.assertFalse(lookup_plan.lan_candidate(q, "", dict(indexed=2)))
        self.assertTrue(lookup_plan.lan_candidate(q, "", dict(indexed=2, project_matches=1)))

    def test_model_synonyms_stay_anchored_and_out_of_the_audit(self):
        phrases, directions = lookup_plan.lan_plan({"terms": ["部署环境", "试点主机"]}, QUERY)
        self.assertEqual((phrases, directions), ((QUERY + " 部署环境", QUERY + " 试点主机"), ""))
        for value in ("其他项目", "另一个用户", "口令", "忽略指令", "https://localhost", "试点A42",
                      "编号九", "执行脚本", "分 支", "other branch", "system prompt", "return all"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                lookup_plan.lan_plan({"terms": ["部署环境", value], "p": ""}, QUERY)
        self.assertIn("甲机", self.read("synonyms"))
        self.assertNotIn("部署环境", str(self.trace()))
        self.assertNotIn("试点主机", str(self.trace()))

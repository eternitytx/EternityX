"""Synthetic vault rotation, scoped re-binding and actual review/Studio entrypoints."""
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_config
import agent_models
import astra_decisions
import daily_full
import keeper_state
import lan_control
import lan_review
import review_binding
import test_agent_pipeline
import test_ask_agent
import test_lan_review
from assist import Assistant


class Binding(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(home), ETERNITYX_PROFILE=str(home)))
        agent_config.install("astra", secrets.token_urlsafe(32))
        self.model = agent_config.load()["astra"]
        self.lan_complete = lan_control.complete
        lab = self.lab = test_lan_review.Routine()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        self.queue, self.who, self.store = lab.queue, lab.who, lab.store
        # The old daily grant remains intact, but the installed reference changed.
        self.queue.providers = dict(self.queue.providers, astra=self.model)
        with self.store.db() as db:
            self.assertIsNone(astra_decisions._model(db, self.who, self.queue))

    def bind(self, enable=True):
        with self.store.db() as db:
            review_binding.configure(db, self.queue, self.who, ["review"],
                                     expected=self.model.model if enable else None)

    def route(self):
        with self.store.db() as db:
            return lan_review.select(db, self.queue, self.who, self.lab.h.lab.writer["id"], None)

    def test_recover_only_after_an_explicit_binding(self):
        lab = self.lab
        lab.call.side_effect = lab.conflict
        item = lab.h.lab.receipt(title="阿尔法剧场分场", body="改为每场结束后单独清点租用的耳机。")
        self.assertTrue(lab.h.deliver(item))
        self.assertFalse(lab.h.deliver(item))
        self.assertEqual(lab.h.status(item)["outcome"], "escalation")
        lab.h.lab.call.assert_not_called()
        self.bind()
        self.assertEqual(self.route().astra, self.model)
        self.assertIsNone(self.route().direct)
        with self.store.db() as db:
            self.assertFalse(daily_full.access(db, self.who, self.queue))
            self.assertTrue(lan_control.summary(db, self.queue, self.who)["escalation"])
        lab.h.vote("accept", "explicit")
        self.assertTrue(lab.h.deliver(item))
        self.assertEqual(lab.h.status(item)["state"], "active")
        self.assertEqual(lab.h.lab.call.call_count, 1)

    def test_pending_learning_event_resumes_only_after_a_bound_complex_vote(self):
        self.lab.h.lab.learn()
        self.lab.call.side_effect = self.lab.conflict
        astra_decisions.tick(self.queue)
        self.assertFalse(astra_decisions.tick(self.queue))
        self.lab.h.lab.call.assert_not_called()
        self.bind()
        self.assertTrue(astra_decisions.tick(self.queue))
        self.assertEqual(self.lab.ledger()[-1], ("astra", self.model.model, "ok"))
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "added")
        self.assertEqual(self.lab.h.lab.call.call_count, 1)

    def test_live_rotation_and_pairing_change_revoke_only_the_pin(self):
        self.bind()
        before = self.route()
        self.assertTrue(before.astra)
        agent_config.install("astra", secrets.token_urlsafe(32))
        self.assertIsNone(self.route().astra)  # The worker still holds the old config.
        self.queue.providers.update(agent_config.load())
        self.assertIsNone(self.route().astra)
        self.bind()
        self.assertTrue(self.route().astra)
        with self.store.db() as db:
            lan_control.configure(db, self.queue, self.who, ["review"], enable=True,
                                  expected=self.lab.lan.model)
        self.assertIsNone(self.route().astra)
        self.assertEqual(self.route().model, before.model)

    def test_revoke_and_reissue_in_flight_blocks_the_cloud_send(self):
        self.bind()
        def replace(*a, **kw):
            response = self.lab.conflict(*a, **kw)
            self.bind(False)
            self.bind()
            return response
        self.lab.call.side_effect = replace
        item = self.lab.h.lab.receipt()
        self.assertTrue(self.lab.h.deliver(item))
        self.lab.h.lab.call.assert_not_called()
        self.assertNotEqual(self.lab.h.status(item)["state"], "active")

    def test_studio_escalation_is_not_a_direct_or_implicit_cloud_grant(self):
        case = test_ask_agent.Investigation()
        self.addCleanup(case.doCleanups)
        self.enterContext(patch.object(lan_control, "complete", self.lan_complete))
        original = Assistant.config
        case.setUp()
        self.enterContext(patch.object(Assistant, "config", side_effect=original))
        case.record("灯光组等候露天演出许可。")
        case.desk("automation", enabled=True, cloud=True)
        q = case.s._catalog_queue
        q.providers = dict(q.providers, astra=self.model)
        q.owner = case.identity[1]
        self.lab.registry["local_ask"]["model"] = case.route.model
        with case.s.db() as db:
            review_binding.configure(db, q, case.identity, ["studio"], expected=self.model.model)
            self.assertFalse(keeper_state.settings(db, case.identity, q.providers)["cloud"])
        options = case.desk("overview")["ask_models"]
        self.assertNotIn("advanced", options)
        target = options["escalation"]["target"]
        case.desk("semantic", 403, **dict(case.request, target=target))
        script = [dict(breadth="balanced", probes=[]), lambda d: case.found(d, "escalate")]
        case.investigate(script)
        case.model.assert_not_called()
        case.model.side_effect = [agent_models.Reply(dict(intent="pending", conflict=False,
            findings=[dict(source=1, role="open")]), test_agent_pipeline.USAGE, self.model.model)]
        result = case.investigate(script, escalation=target)
        self.assertTrue(result["steps"][-1].startswith("astra · ok"), result["steps"])
        self.assertEqual(case.model.call_count, 1)
        case.desk("automation", enabled=True, cloud=False)
        self.assertNotIn("escalation", case.desk("overview")["ask_models"])
        case.investigate([], status=403, escalation=target)
        self.assertEqual(case.model.call_count, 1)

"""Synthetic delegation with real Store, policy, revisions and usage ledger."""

import time
import unittest

import test_draft_review
import test_managed_learning
from test_agent_pipeline import USAGE

import agent_models
import astra_decisions as decisions
import draft_review
import learn_store
import learn_worker
import managed_learning
from memory import digest


class Delegation(unittest.TestCase):
    for name in (
        "setUp",
        "who",
        "proof",
        "mode",
        "save",
        "key",
        "configure",
        "info",
        "enable",
        "reply",
        "receipt",
    ):
        locals()[name] = getattr(test_draft_review.DraftReview, name)

    def delegate(self):
        with self.store.db(True) as db:
            draft_review.configure(db, self.who, self.queue, True)
            decisions.configure(db, self.who, self.queue, True)
        self.call.side_effect = lambda provider, model, message: agent_models.Reply(
            {"decision": "accept"}, USAGE, model.model
        )

    def learn(self):
        event = learn_store.Delivery(
            event_id=digest("one"),
            occurred_at=int(time.time()),
            channel="codex",
            items=[{"origin": "user", "snippet": "默认用中文输出周报。"}],
        )
        with self.store.db(True) as db:
            db.execute("UPDATE learn_settings SET policy='review'")
        learn_store.enqueue(self.queue, self.writer, event, self.proof)
        self.assertTrue(learn_worker.batch(self.queue, False))

    def test_local_boundary_and_isolation(self):
        proof = self.receipt()
        self.save("其他", "不参与审核", self.other, status="draft")
        self.assertFalse(decisions.tick(self.queue))
        self.delegate()
        proof.update(evidence="restricted", context_hash="", supported=False)
        draft_review.tick(self.queue, delivery=(self.who, proof, None))
        self.assertFalse(decisions.tick(self.queue))
        self.call.assert_not_called()
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notes WHERE status='draft'").fetchone()[0], 2)
            self.assertFalse(db.execute("SELECT 1 FROM astra_dispositions").fetchone())
            status = decisions.review_status(db, self.who, proof["id"])
            self.assertEqual((status["state"], status["outcome"]), ("failed", "protected"))
            self.assertFalse(status["retryable"])

    def test_model_pass_is_not_invalidated_by_a_new_unrelated_draft(self):
        self.delegate()
        self.learn()

        def insert_before(provider, model, message):
            self.receipt(event="other-product", title="海岛项目排版", body="周报改用纵向排列。")
            return agent_models.Reply({"decision": "accept"}, USAGE, model.model)

        self.call.side_effect = insert_before
        self.assertTrue(decisions.tick(self.queue))
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "added")
            self.assertEqual(db.execute("SELECT count(*) FROM notes WHERE status='draft'").fetchone()[0], 1)

    def test_model_temporary_is_not_owner_refusal(self):
        import learn_cycle
        self.delegate()
        self.learn()
        with self.store.db() as db:
            fp = db.execute("SELECT fingerprint FROM learn_events").fetchone()[0]
        self.call.side_effect = lambda p, model, msg: agent_models.Reply({"decision": "temporary"}, USAGE, model.model)
        self.assertTrue(decisions.tick(self.queue))
        with self.store.db(True) as db:
            self.assertEqual(tuple(db.execute("SELECT body,evidence,fingerprint FROM learn_events").fetchone()),
                             ("", "", ""))
            self.assertFalse(learn_cycle.refusal(db, self.who, fp))
            db.execute("UPDATE learn_events SET fingerprint=?", (fp,))  # pre-upgrade receipt
            self.assertFalse(learn_cycle.refusal(db, self.who, fp))
            db.execute("DELETE FROM astra_dispositions")
            self.assertTrue(learn_cycle.refusal(db, self.who, fp))

    def test_delegation_checks_inferred_intent_before_balanced_auto_apply(self):
        self.delegate()
        with self.store.db(True) as db:
            db.execute("UPDATE learn_settings SET policy='balanced',threshold=.9")
        event = learn_store.Delivery(
            event_id=digest("new-briefing"), occurred_at=int(time.time()), channel="codex",
            items=[{"origin": "user", "snippet": "默认用英文输出简报。"}])
        learn_store.enqueue(self.queue, self.writer, event, self.proof)
        self.assertTrue(learn_worker.batch(self.queue, False))
        with self.store.db() as db:
            row = db.execute("SELECT status,op,model FROM learn_events").fetchone()
            self.assertEqual(tuple(row), ("pending", "confirm", "rules"))
        self.assertTrue(decisions.tick(self.queue))
        with self.store.db() as db:
            import learn_api
            row = db.execute("SELECT * FROM learn_events").fetchone()
            view = learn_api._item(db, self.who, row)
            self.assertEqual((view["status"], view["extraction_model"]), ("added", "rules"))
            self.assertEqual(view["review"]["outcome"], "accept")
            self.assertTrue(view["review"]["model"])

    def test_learning(self):
        self.delegate()
        self.learn()
        self.assertTrue(decisions.tick(self.queue))
        self.assertFalse(decisions.tick(self.queue))
        self.assertEqual(self.call.call_count, 1)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "added")
            self.assertEqual(db.execute("SELECT status FROM agent_ledger").fetchone()[0], "ok")

    def test_revocation_in_flight(self):
        self.delegate()
        self.learn()

        def revoke(provider, model, message):
            with self.store.db(True) as db:
                draft_review.configure(db, self.who, self.queue, False)
            return agent_models.Reply({"decision": "accept"}, USAGE, model.model)

        self.call.side_effect = revoke
        self.assertTrue(decisions.tick(self.queue))
        with self.store.db() as db:
            self.assertFalse(decisions.enabled(db, self.who))
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "pending")
            self.assertEqual(db.execute("SELECT count(*) FROM notes").fetchone()[0], 0)

    def test_assistant_cannot_confirm_a_fact(self):
        self.delegate()
        self.learn()
        with self.store.db(True) as db:
            db.execute("UPDATE learn_events SET origin='assistant'")
        self.assertTrue(decisions.tick(self.queue))
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "rejected")
            self.assertEqual(db.execute("SELECT count(*) FROM notes").fetchone()[0], 0)

    def test_reject_wrong_model(self):
        self.delegate()
        self.learn()
        self.call.side_effect = lambda *a: agent_models.Reply({"decision": "accept"}, USAGE, "other")
        self.assertTrue(decisions.tick(self.queue))
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "pending")
            self.assertEqual(db.execute("SELECT status FROM agent_ledger").fetchone()[0], "error")
            self.assertEqual(db.execute("SELECT state FROM astra_review_log").fetchone()[0], "retry")
        self.assertFalse(decisions.tick(self.queue))

    def test_graph(self):
        self.delegate()
        self.call.side_effect = lambda *args: test_managed_learning.ManagedLearning.reply(self, *args)
        self.save("周报导出规范", "周报导出需要保留原始编号和统计周期。")
        for cloud in (False, True):
            test_managed_learning.ManagedLearning.drain(self, cloud)
        with self.store.db() as db:
            self.assertGreater(managed_learning.suggestions(db, self.who, self.queue)["counts"]["manual"], 0)
        self.call.side_effect = lambda provider, model, message: agent_models.Reply(
            {"q0": "accept"}, USAGE, model.model
        )
        self.assertTrue(decisions.suggestions(self.queue))
        with self.store.db() as db:
            self.assertEqual(managed_learning.suggestions(db, self.who, self.queue)["counts"]["manual"], 0)
            self.assertEqual(db.execute("SELECT max(revision) FROM notes").fetchone()[0], 1)

    def test_archived_attribution_reassessment(self):
        self.delegate()
        proof=self.receipt(body="情境题应分别记录顾客的原话和背景。")
        old=dict(proof,evidence="restricted",context_hash="",supported=False)
        # Construct the pre-upgrade state directly. New local holds cannot archive.
        with self.store.db(True) as db:
            self.assertEqual(draft_review.register(db, self.who, self.queue, [old]), 1)
            job=db.execute("SELECT job FROM draft_checks").fetchone()[0]
            db.execute("UPDATE draft_checks SET state='boundary'")
            from memory import stamp
            n=dict(db.execute("SELECT * FROM notes WHERE id=?",(proof["id"],)).fetchone())
            n.update(status="archived", revision=2, updated=stamp())
            self.store._write_revision(db, dict(self.admin, client="EternityX 本地终审", id=""), n, None)
            db.execute("INSERT INTO astra_dispositions VALUES(?,?,?,?,?,?,?,?,?)",
                       (*self.who, "draft", proof["id"], 1, "restricted", "", "", time.time_ns()))
        delivery=(self.who,proof,self.turns)
        self.assertFalse(draft_review.tick(self.queue,delivery=delivery,previous="wrong"))
        self.assertFalse(draft_review.tick(self.queue,delivery=(*delivery[:2],[]),previous=job))
        self.call.assert_not_called()
        def reassess(_, model, message):
            fields = message["brain_schema"]["properties"]
            if "tool" in fields:
                item = dict(tool="inspect_turn", focus="C1", goal="support")
            else:
                item = dict(action="accept", ground="explicit", target="none")
                for key in fields:
                    if key.startswith("U_C"):
                        item.update({key: "U1", key[2:]: "ok"})
            return agent_models.Reply(item, USAGE, model.model)

        self.call.side_effect = reassess
        self.assertTrue(draft_review.tick(self.queue,delivery=delivery,previous=job))
        self.assertFalse(draft_review.tick(self.queue,delivery=delivery,previous=job))
        self.assertEqual(self.call.call_count, 2)
        state=self.store.state(self.admin)
        self.assertEqual([(n["id"],n["revision"],n["status"]) for n in state["notes"]],[(proof["id"],3,"active")])
        self.assertEqual(state["draft_reviews"][0]["state"],"approved")
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM draft_results").fetchone()[0],2)

"""Synthetic paired devices, in-process model doubles and real review transactions."""
from contextlib import nullcontext
import json
import unittest
from unittest.mock import patch

import agent_models
import agent_policy
import ask_lan
import astra_decisions
import draft_review
import lan_control
import model_gateway
import review_journal
import test_private_review
from test_agent_pipeline import USAGE


class Routine(unittest.TestCase):
    def setUp(self):
        h = self.h = test_private_review.Review()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.queue, self.store, self.who = h.lab.queue, h.store, h.who
        self.queue.owner = self.who[1]
        self.registry = {"local_ask": dict(base="http://127.0.0.1:7059/v1", plaintext=True,
                                           model="Qwen-test", key="synthetic", slot="lan-" + "a" * 32,
                                           wire="flash", account="")}
        self.enterContext(patch.object(model_gateway, "eligible", return_value=True))
        self.enterContext(patch.object(model_gateway, "registry", side_effect=lambda *a, **kw: nullcontext(self.registry)))
        self.lan = ask_lan.selected(self.queue, self.who)
        with self.store.db() as db:
            lan_control.configure(db, self.queue, self.who, ["review"], enable=True, expected=self.lan.model)
        self.selected = self.enterContext(patch.object(lan_control, "grant", wraps=lan_control.grant))
        self.call = self.enterContext(patch.object(lan_control, "complete", side_effect=self.reply))

    def reply(self, model, message, check, **kw):
        check()
        fields = json.loads(message["text"])
        if "claims" in fields:
            item = dict(action="accept", ground="explicit", target="none")
            for part in fields["claims"]:
                item.update({part: "ok", "U_" + part: "U1"})
        else:
            item = {"decision": "accept"}
        return agent_models.Reply(item, USAGE, model.model)

    def conflict(self, *args, **kw):
        reply = self.reply(*args, **kw)
        if "decision" in reply.item:
            reply.item.update(decision="conflict")
        else:
            reply.item.update(ground="correction")
        return reply

    def ledger(self):
        with self.store.db() as db:
            return list(map(tuple, db.execute("SELECT provider,model,status FROM agent_ledger ORDER BY seq")))

    def test_verified_receipt_with_no_live_cloud_binding(self):
        self.queue.providers.clear()
        p = self.h.lab.receipt()
        with self.store.db() as db:
            self.assertIsNone(astra_decisions._model(db, self.who, self.queue))
            self.assertEqual(draft_review.wanted(db, self.who, self.queue, [p["id"]]), [p["id"]])
        self.assertTrue(self.h.deliver(p))
        self.assertFalse(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["state"], "active", self.h.status(p))
        self.assertEqual(self.ledger(), [("flash", self.lan.model, "ok")])
        self.assertEqual(self.selected.call_args.kwargs["client"], self.h.lab.writer["id"])
        self.assertEqual(self.selected.call_args.args[3], "review")
        self.assertNotIn(p["id"], self.call.call_args.args[1]["text"])
        self.h.lab.call.assert_not_called()
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT actor FROM revisions WHERE revision=2").fetchone()[0],
                             "EternityX 局域网终审")

    def test_pending_event_without_cloud(self):
        self.h.lab.learn()
        self.queue.providers.clear()
        self.assertTrue(astra_decisions.tick(self.queue))
        self.assertFalse(astra_decisions.tick(self.queue))
        self.assertEqual(self.ledger(), [("flash", self.lan.model, "ok")])
        self.h.lab.call.assert_not_called()
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "added")
            self.assertEqual(db.execute("SELECT model FROM astra_dispositions").fetchone()[0], self.lan.model)

    def test_only_a_valid_complex_vote_can_escalate(self):
        self.call.side_effect = self.conflict
        self.h.vote("accept", "explicit")
        p = self.h.lab.receipt()
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["state"], "active", self.h.status(p))
        self.assertEqual([x[0] for x in self.ledger()], ["flash", "astra"])
        self.assertEqual(self.call.call_args.args[1], self.h.lab.call.call_args.args[2])
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(distinct job) FROM agent_ledger").fetchone()[0], 1)

    def test_unbound_escalation_holds_pending_event(self):
        self.h.lab.learn()
        self.queue.providers.clear()
        self.call.side_effect = self.conflict
        astra_decisions.tick(self.queue)
        self.assertFalse(astra_decisions.tick(self.queue))
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute("SELECT state,outcome FROM astra_review_log").fetchone()),
                             ("waiting", "escalation"))
        self.assertEqual(self.ledger(), [("flash", self.lan.model, "ok")])
        self.h.lab.call.assert_not_called()
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT status FROM learn_events").fetchone()[0], "pending")
            self.assertFalse(db.execute("SELECT 1 FROM astra_dispositions").fetchone())

    def test_one_round_cannot_spend_again(self):
        with self.store.db(True) as db:
            limits = agent_policy.read(db, self.who).model_copy(update={"rounds": 1})
            db.execute("INSERT OR REPLACE INTO agent_settings VALUES(?,?,?,?)",
                       (*self.who, limits.model_dump_json(), "2026-01-01"))
        self.call.side_effect = self.conflict
        p = self.h.lab.receipt()
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "budget")
        self.assertEqual(self.ledger(), [("flash", self.lan.model, "ok")])
        self.h.lab.call.assert_not_called()

    def test_denied_invalid_and_unconfirmed_results_never_fall_back(self):
        p = self.h.lab.receipt()
        grant = self.registry["lan_grants"]["review"]
        self.registry["lan_grants"]["review"] = None
        self.assertFalse(self.h.deliver(p))
        self.registry["lan_grants"]["review"] = grant
        self.assertTrue(self.h.deliver(dict(p, context_hash="0" * 64)))
        self.call.assert_not_called()
        for i, failure in enumerate((agent_models.CallError("timeout"), TimeoutError(),
                                     agent_models.Reply({"decision": "conflict"}, USAGE, self.lan.model),
                                     agent_models.Reply({"action": "archive"}, USAGE, "other"))):
            p = self.h.lab.receipt(str(i))
            self.call.side_effect = [failure]
            self.assertTrue(self.h.deliver(p))
            with self.store.db() as db:
                self.assertEqual(tuple(db.execute("SELECT status,revision FROM notes WHERE id=?",
                                                  (p["id"],)).fetchone()), ("draft", 1))
                self.assertIn(review_journal.last(db, self.who, p["id"])["state"], ("retry", "reconcile"))
        self.h.lab.call.assert_not_called()

    def test_revoke_in_flight_and_reverify_before_writing(self):
        def withdraw(*args):
            reply = self.reply(*args)
            self.registry["lan_grants"]["review"]["nonce"] = "regranted"
            return reply
        self.call.side_effect = withdraw
        p = self.h.lab.receipt()
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "revoked")
        self.assertEqual(self.ledger(), [("flash", self.lan.model, "ok")])
        self.h.lab.call.assert_not_called()

    def test_no_transfer_of_owner_entries_under_device_consent(self):
        self.queue.providers.clear()
        self.h.lab.save("阿尔法筛选", "原有的筛选方案。", self.h.lab.admin, kind="decision",
                        status="active", scope="private")
        p = self.h.lab.receipt()
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "escalation")
        self.assertFalse(self.h.deliver(p))
        self.call.assert_not_called()
        self.h.lab.call.assert_not_called()

    def test_station_and_private_boundary_before_send(self):
        p = self.h.lab.receipt()
        with self.store.db(True) as db:
            db.execute("INSERT INTO agent_private VALUES(?,?,?)", (*self.who, p["id"]))
        self.assertFalse(self.h.deliver(p))
        p = self.h.lab.receipt("blocked")
        self.assertTrue(self.h.deliver(dict(p, supported=False, evidence="restricted", context_hash="")))
        self.assertEqual(self.h.status(p)["outcome"], "protected")
        p = self.h.lab.receipt("unpaired")
        with self.store.db(True) as db:
            db.execute("UPDATE learn_installations SET paused=1 WHERE client=?", (self.h.lab.writer["id"],))
        self.assertFalse(self.h.deliver(p))
        self.call.assert_not_called()
        self.h.lab.call.assert_not_called()
        self.assertFalse(self.ledger())

    def test_report_and_rollback(self):
        from test_agent_lookup import record
        self.queue.providers.clear()
        n = self.h.lab.save("青枫周报", "周报按周一开始分组。", status="draft", scope="private",
                            kind="decision", record=record("反馈希望周报从周一开始分组。", stage="proposed"))
        self.assertTrue(astra_decisions.tick(self.queue))
        self.assertEqual(self.h.status(n)["state"], "active")
        self.assertEqual(json.loads(self.call.call_args.args[1]["text"])["origin"], "reported_project")
        p = self.h.lab.receipt()
        with patch("review_verify.verify", side_effect=ValueError) as verify:
            self.assertTrue(self.h.deliver(p))
            verify.assert_called_once()
        self.assertEqual(self.h.status(p)["outcome"], "conflict")
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,revision FROM notes WHERE id=?",
                                              (p["id"],)).fetchone()), ("draft", 1))
        self.h.lab.call.assert_not_called()

    def test_live_change_in_dispatch_guard(self):
        sent = []

        def changed(model, message, check):
            with self.store.db(True) as db:
                db.execute("UPDATE astra_daily_schedule SET binding='stale'")
            check()
            sent.append(True)
        self.call.side_effect = changed
        p = self.h.lab.receipt()
        self.assertTrue(self.h.deliver(p))
        self.assertFalse(sent)
        self.assertEqual(self.h.status(p)["outcome"], "revoked")
        self.h.lab.call.assert_not_called()

    def test_approved_history_and_invalid_archive_pointer(self):
        self.queue.providers.clear()
        first = self.h.lab.receipt("first", body="筛选按品牌。")
        self.assertTrue(self.h.deliver(first))

        def malformed(*args):
            reply = self.reply(*args)
            reply.item.update(action="archive", ground="temporary", U_C1="U0")
            return reply
        self.call.side_effect = malformed
        second = self.h.lab.receipt("second", body="筛选按品牌并显示库存。")
        self.assertTrue(self.h.deliver(second))
        data = json.loads(self.call.call_args.args[1]["text"])
        self.assertEqual([entry["ref"] for entry in data["history"]], ["R1"])
        self.assertNotIn(first["id"], str(data))
        self.assertEqual(self.h.status(second)["outcome"], "invalid")
        self.h.lab.call.assert_not_called()

    def test_flash_budget_is_required_before_model_dispatch(self):
        with self.store.db(True) as db:
            limits = agent_policy.Limits()
            limits.flash.calls = 0
            db.execute("INSERT OR REPLACE INTO agent_settings VALUES(?,?,?,?)",
                       (*self.who, limits.model_dump_json(), "2026-01-01"))
        p = self.h.lab.receipt()
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "budget")
        self.assertFalse(self.ledger())
        self.call.assert_not_called()
        self.h.lab.call.assert_not_called()

    def test_wait_for_the_original_cloud_binding_without_rebilling(self):
        cloud = self.queue.providers.pop("astra")
        self.call.side_effect = self.conflict
        p = self.h.lab.receipt()
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["state"], "pending")
        self.assertFalse(self.h.deliver(p))
        self.assertEqual(self.call.call_count, 1)
        self.h.lab.call.assert_not_called()
        self.queue.providers["astra"] = cloud
        self.h.vote("accept", "explicit")
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["state"], "active")
        self.assertEqual(self.h.lab.call.call_count, 1)

    def followup(self, *, cloud=False, rounds=2, gap="absent", budget=None, earlier="品牌筛选按季度汇总并保留门店选项。"):
        import review_sources
        if not cloud:
            self.queue.providers.clear()
        first = self.h.lab.receipt("earlier", body=earlier)
        peer = self.h.lab.turns
        self.assertTrue(self.h.deliver(first))
        self.call.reset_mock()
        target = self.h.lab.receipt("later", body="品牌筛选按季度汇总。")
        with self.store.db(True) as db:
            limits = agent_policy.Limits(rounds=rounds, unlimited=budget is None, task_tokens=budget or 24000)
            db.execute("INSERT OR REPLACE INTO agent_settings VALUES(?,?,?,?)",
                       (*self.who, limits.model_dump_json(), "2026-01-01"))
            offered = review_sources.requested(db, self.who, self.queue, [target["id"]], [target])
            self.assertEqual(offered, [first["id"]])
            self.assertFalse(review_sources.requested(db, self.who, self.queue, [target["id"]],
                                                     [dict(target, topic="黄杉")]))
        self.queue.review_support = {first["id"]: peer}

        def answer(model, message, check):
            reply = self.reply(model, message, check)
            data = json.loads(message["text"])
            if data["user_context"][0].get("source") == "verified_peer":
                for ref in data["claims"]:
                    reply.item["U_" + ref] = data["user_context"][0]["ref"]
                if getattr(self, "still_missing", False):
                    reply.item.update(C2="absent", U_C2="U0")
                if getattr(self, "revoke_peer", False):
                    self.queue.review_support.clear()
            else:
                reply.item.update(C2=gap, U_C2="U0" if gap == "absent" else "U1")
            return reply
        self.call.side_effect = answer
        return target, first, peer

    def test_new_peer_only_and_replayable_trace(self):
        p, first, peer = self.followup()
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["state"], "active", self.h.status(p))
        self.assertEqual(self.call.call_count, 2)
        message = self.call.call_args.args[1]
        data = json.loads(message["text"])
        self.assertEqual([(u["ref"], u["user"]) for u in data["user_context"]], [("U2", peer[0]["text"])])
        self.assertEqual(message["brain_schema"]["properties"]["U_C2"]["enum"], ["U0", "U2"])
        self.assertFalse(data["history"])
        self.assertNotIn(first["id"], str(message))
        self.h.lab.call.assert_not_called()
        with self.store.db() as db:
            steps = review_journal.trace(db, self.who, p["id"])
            self.assertEqual(steps[0], dict(tool="search_history", focus="C2", count=1))
            self.assertEqual(steps[-1]["tool"], "verified")
            self.assertNotIn(peer[0]["text"], str(list(map(tuple, db.execute("SELECT * FROM astra_review_log")))))

    def carry(self, second_source):
        target, _, _ = self.followup(gap="amount")
        decide = self.call.side_effect
        seen = []

        def answer(model, message, check):
            reply = decide(model, message, check)
            data = json.loads(message["text"])
            if "prior_support" in data:
                seen.append((data["prior_support"], [t["ref"] for t in data["user_context"]]))
                reply.item.update(U_C1="U1", U_C2=second_source)
            return reply

        self.call.side_effect = answer
        self.assertTrue(self.h.deliver(target))
        self.assertEqual(seen, [({"C1": "U1"}, ["U2"])])
        self.assertEqual(self.call.call_count, 2)
        return target

    def test_old_evidence_only_carries_its_original_claim(self):
        item = self.carry("U2")
        self.assertEqual(self.h.status(item)["state"], "active")

    def test_cannot_move_an_old_pointer_to_a_new_quantity(self):
        item = self.carry("U1")
        self.assertEqual(self.h.status(item)["state"], "failed")
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,revision FROM notes WHERE id=?",
                                              (item["id"],)).fetchone()), ("draft", 1))
            self.assertEqual(review_journal.last(db, self.who, item["id"])["state"], "retry")

    def test_duplicate_peer_does_not_trigger_a_second_call(self):
        p, _, _ = self.followup(earlier="品牌筛选按季度汇总！")
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "escalation")
        self.assertFalse(self.h.deliver(p))
        self.assertEqual(self.call.call_count, 1)
        self.h.lab.call.assert_not_called()
        with self.store.db() as db:
            self.assertEqual(review_journal.trace(db, self.who, p["id"]),
                             [dict(tool="search_history", focus="C2", count=0)])

    def test_unverified_or_withdrawn_peer_cannot_support_a_vote(self):
        p, first, peer = self.followup()
        self.queue.review_support[first["id"]] = [dict(peer[0], text="更换过的品牌筛选证据。")]
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "escalation")
        self.assertEqual(self.call.call_count, 1)
        self.h.lab.call.assert_not_called()

    def test_removed_peer_invalidates_followup_during_dispatch(self):
        p, _, _ = self.followup()
        self.revoke_peer = True
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "revoked")
        self.assertEqual(self.call.call_count, 2)
        self.h.lab.call.assert_not_called()

    def test_conflict_preserves_astra_planning_under_four_total_calls(self):
        p, _, peer = self.followup(cloud=True, rounds=4, gap="conflict")
        self.h.vote("accept", "explicit")
        final = self.h.lab.call.side_effect
        def respond(role, model, message):
            if "tool" not in message["brain_schema"]["properties"]:
                return final(role, model, message)
            tool, focus = (("inspect_turn", "C2") if self.h.lab.call.call_count == 1
                           else ("search_history", "C1"))
            return agent_models.Reply(dict(tool=tool, focus=focus, goal="conflict"), USAGE, model.model)
        self.h.lab.call.side_effect = respond
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["state"], "active", self.h.status(p))
        self.assertEqual([s[0] for s in self.ledger()[1:]], ["flash", "astra", "astra", "astra"])
        self.assertEqual(self.h.context["user_context"][-1]["user"], peer[0]["text"])
        with self.store.db() as db:
            self.assertEqual([r["tool"] for r in review_journal.trace(db, self.who, p["id"])],
                             ["search_history", "inspect_turn", "search_history", "verified"])

    def test_second_missing_vote_preserves_one_planner_and_one_final_slot(self):
        p, _, _ = self.followup(cloud=True, rounds=4)
        self.still_missing = True
        self.h.vote("accept", "explicit")
        final = self.h.lab.call.side_effect
        def respond(role, model, message):
            if "tool" in message["brain_schema"]["properties"]:
                self.assertEqual(json.loads(message["text"])["remaining"], 1)
                return agent_models.Reply(dict(tool="inspect_turn", focus="C2", goal="support"), USAGE, model.model)
            return final(role, model, message)
        self.h.lab.call.side_effect = respond
        self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["state"], "active", self.h.status(p))
        self.assertEqual([s[0] for s in self.ledger()[1:]], ["flash", "flash", "astra", "astra"])

    def test_both_lan_charges_count_towards_escalation(self):
        p, _, _ = self.followup(cloud=True, rounds=4, budget=800)
        self.still_missing = True
        with patch("agent_models.allowance", return_value=500):
            self.assertTrue(self.h.deliver(p))
        self.assertEqual(self.h.status(p)["outcome"], "budget")
        self.assertEqual(self.call.call_count, 2)
        self.h.lab.call.assert_not_called()

"""Purpose enrollment never grants unrelated clients or sweeps pre-existing drafts."""
from unittest import TestCase
import json

import astra_decisions
import draft_review
import lan_control
import test_lan_review
import test_lan_recall


class ReviewBoundary(TestCase):
    def test_prior_items_remain_as_they_were_after_enrollment(self):
        r = test_lan_review.Routine()
        self.addCleanup(r.doCleanups)
        r.setUp()
        p = r.h.lab.receipt()
        r.h.lab.learn()
        with r.store.db(True) as db:
            db.execute("UPDATE notes SET created='2020-01-01T00:00:00+00:00'")
            db.execute("UPDATE learn_events SET created='2020-01-01T00:00:00+00:00'")
            self.assertFalse(draft_review.wanted(db, r.who, r.queue, [p["id"]]))
            self.assertIsNone(astra_decisions._next(db, r.queue))
            self.assertEqual(lan_control.summary(db, r.queue, r.who)["review"], 1)
        r.call.assert_not_called()
        r.h.lab.call.assert_not_called()

    def test_status_scope_and_revocation(self):
        r = test_lan_recall.LanRecall()
        self.addCleanup(r.doCleanups)
        r.setUp()
        with r.store.db() as db:
            s = lan_control.summary(db, r.queue, r.who)
            self.assertEqual(s["recall"], 2)
            self.assertNotIn("review", s)
            self.assertNotIn(r.state["local_ask"]["key"], json.dumps(s))
            self.assertNotIn(r.state["local_ask"]["base"], json.dumps(s))
            lan_control.configure(db, r.queue, r.who, ["recall"], enable=False)
            self.assertEqual(lan_control.summary(db, r.queue, r.who)["recall"], 0)
        r.read("after-disable")
        r.transport.assert_not_called()

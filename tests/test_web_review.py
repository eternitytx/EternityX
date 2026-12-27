"""Single-sentence web intake with an isolated reviewer and real grant checks."""
import json
import time
import unittest

import astra_decisions
import chatgpt_web
import learn_worker
import test_lan_review
import web_review


class WebVote(unittest.TestCase):
    setUp = test_lan_review.Routine.setUp
    reply = test_lan_review.Routine.reply

    def submit(self):
        bridge = chatgpt_web.Bridge(self.store, 19741)
        bridge.queue = self.queue
        with self.store.db(True) as db:
            db.executescript(chatgpt_web.SCHEMA)
            db.execute("UPDATE learn_settings SET policy='balanced',enabled=1")
            owner = db.execute("SELECT id FROM clients WHERE project=? AND user=? AND access='studio'",self.who).fetchone()[0]
            selection = web_review.option(db,self.queue,self.who)[1]
            token,_ = bridge.enroll(db,(self.who,owner,"capture",selection),"capture")
        data = dict(sequence=1,text="我决定青柠看板的图例默认使用淡紫色。",sent=int(time.time()),id="b"*32)
        self.assertEqual(bridge.capture(token,data)["accepted"],1)
        self.assertTrue(learn_worker.batch(self.queue,False))

    def test_vote(self):
        self.submit()
        self.assertTrue(astra_decisions.tick(self.queue))
        self.assertFalse(astra_decisions.tick(self.queue))
        self.call.assert_called_once()
        self.assertEqual(json.loads(self.call.call_args.args[1]["text"])["existing"],[])
        self.h.lab.call.assert_not_called()
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute("""SELECT l.status,n.scope,n.status FROM learn_events l
                JOIN notes n ON n.id=l.note WHERE l.channel='chatgpt'""").fetchone()), ("added","private","active"))

    def test_rotation(self):
        self.submit()
        self.registry["lan_grants"]["review"]["nonce"] = "different"
        self.assertFalse(astra_decisions.tick(self.queue))
        self.call.assert_not_called()
        self.h.lab.call.assert_not_called()

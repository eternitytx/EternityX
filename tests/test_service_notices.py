"""Exercise notice delivery through the public interfaces, in an isolated store."""
import json
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
import learn_store
import service_notices
import sync_policy
from test_store import Store, Stub, app_for


class Compatibility(TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()), Stub())
        self.api = self.enterContext(TestClient(app_for(self.store, 19741, agent_providers={}), base_url="http://127.0.0.1:19741"))
        self.key = self.store.issue("reader", "demo", "Codex", "write", True)
        self.actor = self.store.auth(self.key)
        self.api.headers["Authorization"] = "Bearer " + self.key
        self.query = dict(query="蓝台演出", limit=4)
        self.uid = self.actor["id"]

    def bind(self):
        who = "demo", "reader"
        with self.store.db(True) as db:
            learn_store.bump(db, who)
            db.execute("UPDATE learn_settings SET enabled=1")
            learn_store.bind(db, who, self.uid, True, "codex", "Demo")
            learn_store.pin(db, who, self.uid, "9"*64)

    def search(self, **kw):
        result = self.api.post("/v1/search", json=self.query, **kw)
        self.assertEqual(result.status_code, 200)
        return result.json()

    def test_mcp_notice_outside_items_shared_with_http(self):
        self.assertNotIn("service_notice", self.search())
        self.bind()
        def call():
            packet = dict(jsonrpc="2.0", id=3, method="tools/call",
                          params=dict(name="eternityx_search", arguments=self.query))
            headers = {"Accept":"application/json, text/event-stream", "MCP-Protocol-Version":"2025-06-18"}
            return self.api.post("/mcp", headers=headers, json=packet).json()["result"]
        rpc = call()
        self.assertIn("未上报", str(rpc["content"]))
        payload = json.loads(rpc["content"][0]["text"])
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["service_notice"]["code"], "unreported")
        self.assertNotIn("service_notice", self.search())
        self.assertNotIn("service_notice", str(call()))
        with self.store.db(True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notes").fetchone()[0], 0)
            db.execute("DELETE FROM clients WHERE id=?", (self.uid,))
            self.assertFalse(db.execute("SELECT 1 FROM service_notice_receipts").fetchone())

    def test_legacy_context_unchanged_and_current_not_prompted(self):
        self.bind()
        before = self.api.post("/v1/context", json=self.query).json()
        self.assertEqual(before, {"text":"", "items":[]})
        self.assertNotIn("service_notice", self.api.get("/v1/capabilities").json())
        opt = {"X-EternityX-Notices":"1"}
        after = self.api.post("/v1/context", headers=opt, json=self.query).json()
        self.assertEqual(after.pop("service_notice")["code"], "unreported")
        self.assertEqual(after, before)
        headers = {sync_policy.HEADER: "codex/"+sync_policy.VERSION}
        self.api.get("/v1/capabilities", headers=headers).raise_for_status()
        with self.store.db(True) as db:
            db.execute("DELETE FROM service_notice_receipts")
        self.assertNotIn("service_notice", self.search())

    def test_opt_in_plain_text_old_version(self):
        self.bind()
        headers = {sync_policy.HEADER: "codex/1.0.0-beta.1"}
        self.api.get("/v1/capabilities", headers=headers).raise_for_status()
        self.assertNotIn("service_notice", self.search(headers={"X-EternityX-Notices":"0"}))
        headers = {"X-EternityX-Notices":"text"}
        result = self.api.post("/v1/context", headers=headers, json=self.query).json()
        self.assertEqual(result["service_notice"]["code"], "update")
        self.assertIn("低于兼容下限", result["text"])
        self.assertEqual(result["items"], [])
        self.assertNotIn("service_notice", self.search())

    def test_expiry_queue_and_announcement_are_bounded(self):
        self.bind()
        self.api.get("/v1/capabilities", headers={sync_policy.HEADER:"codex/"+sync_policy.VERSION})
        with self.store.db(True) as db:
            db.execute("UPDATE clients SET expires=? WHERE id=?", (int(time.time())+3600,self.uid))
            db.execute("INSERT OR REPLACE INTO automation_activity VALUES(?,?,?,?)",
                       (self.uid, 1, json.dumps(dict(pending=12)), int(time.time())))
        other = self.store.issue("other", "demo", "Codex", "write", True)
        self.assertNotIn("service_notice", self.search(headers={"Authorization":"Bearer "+other}))
        self.assertEqual(self.search()["service_notice"]["code"], "expiry")
        self.assertEqual(self.search()["service_notice"]["code"], "pending")
        with patch.object(service_notices, "ANNOUNCEMENT", ("sample",time.time()+60,"演示服务通知")):
            self.assertEqual(self.search()["service_notice"]["code"], "service")
            self.assertNotIn("service_notice", self.search())

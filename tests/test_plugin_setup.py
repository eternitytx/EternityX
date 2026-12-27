"""Installed files only, a disposable Codex home and the loopback Studio fixture."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
from unittest import TestCase
from uuid import uuid4

import httpx
import test_device_pairing as fixture


class PluginSetup(TestCase):
    setUp = fixture.PairFlow.setUp
    start = fixture.PairFlow.start
    studio = fixture.PairFlow.studio

    def test_pair_and_hooks(self):
        bridge = Path(__file__).resolve().parents[1] / "plugins/etxm/bridge"
        host = self.home / "codex"
        host.mkdir(mode=0o700)
        project = self.home / "demo"
        project.mkdir()
        env = dict(os.environ, HOME=str(self.home), CODEX_HOME=str(host))
        session = str(uuid4())
        with sqlite3.connect(host / "state_5.sqlite") as db:
            db.execute("CREATE TABLE threads(id,source,thread_source,agent_path,attached_thread_parent_id,originator)")
            db.execute("INSERT INTO threads VALUES(?,'vscode','user',NULL,NULL,'Codex Desktop')", (session,))
        self.store.save(self.store.auth(self.owner), dict(title="青枫排期", body="青枫排期的验收日是周五", kind="fact"))
        response = self.local.post("/v1/studio/learning", headers=fixture.bearer(self.owner),
            json=dict(op="settings", version=0, enabled=True, policy="balanced", model="rules", threshold=.94))
        self.assertEqual(response.status_code, 200)
        code = self.start()
        proc = subprocess.Popen([bridge, "pair"], cwd=project, env=env, text=True, stdout=subprocess.PIPE)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 4)
        self.addCleanup(proc.terminate)
        origin, nonce = proc.stdout.readline().strip().split()[-1].split("/#")
        profile = host / "eternityx-plugin/access.json"
        with httpx.Client(base_url=origin, trust_env=False) as ui:
            self.assertIn("一次性配对码", ui.get("/").text)
            self.assertEqual(ui.post("/status", json={}).status_code, 403)
            ui.headers.update({"Origin": origin, "X-Pair": nonce})
            start = dict(url=self.url, code=code, confirm=True, learning=True)
            self.assertEqual(ui.post("/start", json=start).status_code, 200)
            for _ in range(90):
                state = ui.post("/status", json={}).json()
                if state["state"] == "waiting":
                    self.assertFalse(profile.exists())
                    self.studio("pair_approve", pair=self.ident, pin=state["pin"]).raise_for_status()
                    break
                time.sleep(.05)
            for _ in range(100):
                state = ui.post("/status", json={}).json()
                if state["state"] in ("failed", "done"):
                    break
                time.sleep(.1)
            self.assertEqual(state["state"], "done")
            self.assertTrue(state["learning"])
            self.assertEqual(ui.post("/start", json=start).status_code, 409)
        self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(code, profile.read_text())

        def run(mode, *packets):
            return subprocess.check_output([bridge, mode], cwd=project, env=env, text=True, timeout=15,
                                           input="".join(json.dumps(p)+"\n" for p in packets))

        hello = dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-06-18",
                     capabilities={}, clientInfo=dict(name="test", version="1")))
        listing = dict(jsonrpc="2.0", id=2, method="tools/list", params={})
        names = {t["name"] for t in json.loads(run("mcp", hello, listing).splitlines()[-1])["result"]["tools"]}
        self.assertIn("eternityx_search", names)
        call = dict(jsonrpc="2.0", id=3, method="tools/call",
                    params=dict(name="etxm_search", arguments={"query": "青枫排期"}))
        lines = run("mcp-etxm", hello, listing, call).splitlines()
        short_names = {t["name"] for t in json.loads(lines[1])["result"]["tools"]}
        self.assertEqual(short_names, {n.replace("eternityx_", "etxm_") for n in names})
        self.assertIn("周五", str(json.loads(lines[2])["result"]))
        # Exercise the HTTP namespace on the same grant, including a legacy
        # listing after the short one to guard against shared-schema mutation.
        headers = fixture.bearer(json.loads(profile.read_text())["token"])
        headers["Accept"] = "application/json, text/event-stream"
        headers["MCP-Protocol-Version"] = "2025-06-18"
        scoped = dict(headers, **{"X-ETXM-Namespace":"etxm"})
        def rpc(packet, auth):
            response = self.http.post("/mcp", headers=auth, json=packet)
            response.raise_for_status()
            return response.json()["result"]
        self.assertIn("etxm_search", {t["name"] for t in rpc(listing, scoped)["tools"]})
        self.assertIn("周五", str(rpc(call, scoped)))
        self.assertIn("eternityx_search", {t["name"] for t in rpc(listing, headers)["tools"]})
        question = dict(hook_event_name="UserPromptSubmit", prompt="青枫排期的验收日是什么时候？",
                        session_id=session, turn_id=str(uuid4()), cwd=str(project))
        self.assertEqual(json.loads(run("hook", dict(question, cwd=str(self.home)))), {})
        from unittest.mock import patch
        with patch("sync_policy.VERSION", "1.0.0-beta.9"):
            notice = json.loads(run("hook", question))
            self.assertIn("周五", notice["hookSpecificOutput"]["additionalContext"])
            self.assertIn("1.0.0-beta.9", notice["systemMessage"])
            again = json.loads(run("hook", dict(question, turn_id=str(uuid4()))))
            self.assertNotIn("systemMessage", again)
        turn = dict(question, turn_id=str(uuid4()), prompt="记住：青枫排期的验收代号为海星九号")
        run("hook", turn)
        run("hook", dict(turn, hook_event_name="Stop", last_assistant_message="好的。", stop_hook_active=False))
        for _ in range(40):
            with self.store.db() as db:
                count = db.execute("SELECT count(*) FROM learn_events").fetchone()[0]
            if count:
                break
            time.sleep(.1)
        self.assertEqual(count, 1)

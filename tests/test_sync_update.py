"""Synthetic client reports, isolated host code and no model/network access."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from test_store import Store, Stub, app_for
from adapters.eternityx.sync_version import HEADER, VERSION, announce
import sync_policy
import sync_upgrade
import device_registry


class Sync(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_reports_and_scope(self):
        s = Store(self.folder / "db", Stub())
        token = s.issue("demo", "space", "Codex", "write", True)
        uid = s.auth(token)["id"]
        http = self.enterContext(TestClient(app_for(s, 19741, agent_providers={})))
        http.headers["Authorization"] = "Bearer " + token
        self.assertNotIn("sync_update", http.get("/v1/capabilities").json())
        for version, state in [("1.0.0-beta.3", "available"), ("1.0.0-beta.1", "required"),
                               ("1.0.0-beta.10", "ahead"), (VERSION, "current")]:
            http.headers[HEADER] = "codex/" + version
            reply = http.get("/v1/capabilities").json()
            self.assertEqual(reply["sync_update"]["state"], state)
        with s.db() as db:
            a, b = [dict(id=uid)], [dict(id=uid)]
            device_registry.with_hosts(db, ("space","demo"), a)
            device_registry.with_hosts(db, ("other","demo"), b)
            self.assertEqual(a[0]["sync"]["current"], VERSION)
            self.assertEqual(b[0]["sync"]["state"], "unknown")
        http.headers[HEADER] = "hermes/1.0.0-beta.3"
        with patch.object(sync_policy, "WITHDRAWN", {"1.0.0-beta.3"}):
            r = http.post("/v1/context", json=dict(query="练习场安排",limit=4)).json()
            self.assertEqual((r["items"], r["text"], r["sync_update"]["state"]), ([], "", "blocked"))
            self.assertEqual(http.post("/v1/memories", json={}).status_code, 503)
        http.headers[HEADER] = "hermes/<invalid>"
        self.assertNotIn("sync_update", http.get("/v1/capabilities").json())
        with s.db(True) as db:
            db.execute("DELETE FROM clients WHERE id=?", (uid,))
            self.assertFalse(db.execute("SELECT 1 FROM sync_versions WHERE client=?", (uid,)).fetchone())

    def test_busy_store_retries_only_metadata_and_never_overwrites_a_new_report(self):
        from unittest.mock import Mock
        s = Store(self.folder / "db", Stub())
        uid = s.auth(s.issue("demo", "space", "Codex", "write", True))["id"]
        args = uid, "space", "demo"
        tasks = Mock()
        with s.db() as db:
            db.executescript(device_registry.SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            sync_policy._record(s, args, "codex", "1.0.0-beta.3", 123.1, tasks)
        retry, *params = tasks.add_task.call_args.args
        retry(*params)
        with s.db() as db:
            self.assertEqual(db.execute("SELECT version FROM sync_versions").fetchone()[0], "1.0.0-beta.3")
        sync_policy._record(s, args, "codex", VERSION, 123.2)
        retry(*params)
        with s.db() as db:
            self.assertEqual(db.execute("SELECT version FROM sync_versions").fetchone()[0], VERSION)

    def test_notice_once_and_no_server_commands(self):
        info = dict(channel="codex", current=VERSION, latest="1.0.0-beta.9",
                    state="available", command="untrusted text")
        profile = self.folder / "profile"
        self.assertFalse(announce(profile, info, "hermes"))
        self.assertFalse(announce(profile, dict(info,latest="2;unsafe"), "codex"))
        message = announce(profile, info, "codex")
        self.assertNotIn("untrusted text", message)
        self.assertIn("确认", message)
        self.assertFalse(announce(profile, info, "codex"))
        self.assertTrue(announce(profile, dict(info,latest="1.0.0-beta.10"), "codex"))

    def test_explicit_update_and_rollback_preserve_pending(self):
        folder = self.folder / "provider"
        folder.mkdir()
        for name in ("provider.py", "__init__.py", "pending.sqlite", "access.json"):
            (folder / name).write_bytes(b"synthetic")
        if (sync_upgrade.SRC / "adapters/eternityx/queue_crypto.py").exists():
            (folder / "queue_crypto.py").write_text("")
        targets = [("hermes", folder)]
        with self.assertRaises(ValueError):
            sync_upgrade.upgrade(targets, "")
        write = sync_upgrade.atomic
        def fail(path, data, mode):
            if path == folder / "provider.py" and data != b"synthetic":
                raise OSError
            write(path, data, mode)
        with patch.object(sync_upgrade, "atomic", fail), self.assertRaises(OSError):
            sync_upgrade.upgrade(targets, VERSION)
        self.assertFalse((folder / "sync_version.py").exists())
        self.assertGreater(sync_upgrade.upgrade(targets, VERSION), 0)
        self.assertEqual(sync_upgrade.upgrade(targets, VERSION), 0)
        for name in ("pending.sqlite", "access.json"):
            self.assertEqual((folder / name).read_bytes(), b"synthetic")

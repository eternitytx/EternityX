import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature
import server_update as u


class Update(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.job = u.Supervisor(self.root, self)
        self.f = self.job.folder
        (self.root/"releases/1111111").mkdir(parents=True)
        u.point(self.root,"1111111")
        (self.root/"current/requirements.lock").write_text("same")
        (self.root/"data").mkdir()
        db = sqlite3.connect(self.root/"data/eternityx.sqlite")
        db.execute("CREATE TABLE notes(body TEXT)")
        db.execute("INSERT INTO notes VALUES ('sample')")
        db.commit()
        db.close()
        self.key = Ed25519PrivateKey.generate()
        self.enterContext(patch.object(u, "KEY", self.key.public_key().public_bytes_raw().hex()))
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr("mac/service", "service")
            z.writestr("src/eternityx.py", "service")
            z.writestr("requirements.lock", "same")
        self.archive = stream.getvalue()
        self.m = dict(channel=u.CHANNELS[0], base="1111111", version="2222222", serial=2,
                      sha256=hashlib.sha256(self.archive).hexdigest(), notes="sample", migration=False)
        self.enterContext(patch.object(u,"fetch", self.source))
        self.failure = False
        self.running = True

    def source(self, folder, channel, name, limit):
        if name.endswith(".zip"):
            return self.archive
        data = json.dumps(self.m)
        return json.dumps(dict(payload=data,signature=self.key.sign(data.encode()).hex())).encode()

    def stop(self):
        self.running = False

    def start(self):
        self.running = True

    def verify(self):
        if not self.running or (self.failure and (self.root/"current").resolve().name=="2222222"):
            raise RuntimeError("health")

    def idle(self):
        u.save(self.f/"policy", dict(u.DEFAULT, mode="idle"))
        (self.f/"activity").touch()
        os.utime(self.f/"activity", (1,1))

    def test_idle_and_backup(self):
        self.job.tick()
        self.assertEqual(u.read(self.job.status)["state"], "available")
        self.idle()
        self.job.tick()
        self.assertEqual((self.root/"current").resolve().name,"2222222")
        path = next((self.root/"backups").glob("*/data/eternityx.sqlite"))
        self.assertEqual(path.read_bytes(), (self.root/"data/eternityx.sqlite").read_bytes())

    def test_confirmation_and_rollback(self):
        self.idle()
        u.save(self.f/"policy",dict(u.DEFAULT,mode="confirm"))
        self.job.tick()
        self.assertEqual((self.root/"current").resolve().name,"1111111")
        self.failure = True
        u.save(self.f/"approval",self.m)
        (self.f/"check").touch()
        with self.assertRaises(RuntimeError):
            self.job.tick()
        self.assertEqual(u.read(self.job.status)["state"],"rolled_back")
        self.assertEqual((self.root/"current").resolve().name,"1111111")
        self.assertTrue(self.running)
        self.assertFalse(self.job.journal.exists())

    def test_unsigned_corrupt_or_migration(self):
        with self.assertRaises(InvalidSignature):
            u.manifest(self.source(None,None,"manifest.json",0).replace(b"sample",b"tamper"),self.m["channel"],u.KEY)
        self.idle()
        self.archive += b"x"
        with self.assertRaises(ValueError):
            self.job.tick()
        self.m["migration"] = True
        (self.f/"check").touch()
        self.job.tick()
        self.assertEqual(u.read(self.job.status)["state"],"manual")
        self.assertEqual((self.root/"current").resolve().name,"1111111")


class Operator(unittest.TestCase):
    def test_studio_scope(self):
        from fastapi.testclient import TestClient
        from test_store import Store, Stub, app_for
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = home/"EternityX"
        (root/"updates").mkdir(parents=True)
        (root/"config").mkdir(mode=0o700)
        u.save(root/"config/studio.json",dict(user="owner",project="demo"))
        (root/"current").symlink_to("releases/1111111")
        self.enterContext(patch.dict(os.environ,HOME=str(home),ETXM_MANAGED_ROOT=str(root)))
        store = Store(root/"data", Stub())
        client = self.enterContext(TestClient(app_for(store,19741,agent_providers={})))
        def post(user):
            token = store.issue(user,"demo","Studio","studio",True)
            response = client.post("/v1/studio/server-update",json={"op":"status"},
                                   headers={"Authorization":"Bearer "+token})
            self.assertEqual(response.status_code,200)
            return response.json()
        self.assertEqual(post("owner")["policy"],u.DEFAULT)
        self.assertEqual(post("member")["state"],"restricted")

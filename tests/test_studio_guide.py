"""First-run checkpoints and CLI, with no external service or live operator."""
import json
from pathlib import Path
import subprocess
import tempfile
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from test_store import Store, Stub, app_for
from etxm.__main__ import setup
import studio_guide
import web_portal


class FirstRun(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root / "data", Stub())
        self.owner = self.store.issue("demo", "space", "Studio", "studio", True)
        app = app_for(self.store, 19741, agent_providers={})
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1:19741"))

    def request(self, data=None, key=None):
        headers = {"Authorization": "Bearer " + (key or self.owner)}
        if data is None:
            return self.client.get("/v1/studio/state", headers=headers)
        return self.client.post("/v1/studio/guide", headers=headers, json=data)

    def test_resume_and_isolation(self):
        first = self.request().json()["guide"]
        self.assertEqual(first, dict(step=1, state="active", revision=1))
        later = dict(first, state="later", step=4)
        self.assertEqual(self.request(later).json(), dict(later, revision=2))
        self.assertEqual(self.request(later).status_code, 400)
        new_session = self.store.issue("demo", "space", "Studio", "studio", True)
        self.assertEqual(self.request(key=new_session).json()["guide"], dict(later, revision=2))
        for name, space in (("second", "space"), ("demo", "another")):
            other = self.store.issue(name, space, "Studio", "studio", True)
            self.assertIsNone(self.request(key=other).json()["guide"])
        self.assertEqual(self.request(dict(step=7, state="done", revision=2)).status_code, 200)
        self.assertEqual(self.request().json()["guide"]["state"], "done")
        self.assertEqual(self.request().json()["notes"], [])

    def test_existing_empty_account_and_skip(self):
        with self.store.db(True) as db:
            db.execute("INSERT INTO members VALUES('old','before','owner','previous')")
        old = self.store.issue("before", "old", "Studio", "studio", True)
        self.assertIsNone(self.request(key=old).json()["guide"])
        skipped = dict(step=2, state="skipped", revision=0)
        self.assertEqual(self.request(skipped, old).status_code, 200)
        self.assertEqual(self.request(key=old).json()["guide"], dict(skipped, revision=1))
        self.assertEqual(self.request().json()["guide"]["step"], 1)

    def test_permissions_and_validation(self):
        data = dict(step=1, state="active", revision=1)
        for role, private in (("studio", False), ("read", True)):
            client = self.store.issue("demo", "space", "viewer", role, private)
            self.assertEqual(self.request(data, client).status_code, 403)
        for change in (dict(step=8), dict(step=True), dict(answer="no"), dict(state="done")):
            self.assertIn(self.request(dict(data, **change)).status_code, (400, 422))
        with patch.object(studio_guide, "save", side_effect=PermissionError):
            self.assertEqual(self.request(dict(data, step=2)).status_code, 400)
        self.assertEqual(self.request().json()["guide"], data)

    def test_assets_and_cli(self):
        html, assets = web_portal._release_assets()
        for file in ("guide.css", "guide.js"):
            url, = [key for key in assets if key.endswith("/" + file)]
            self.assertIn(url.encode(), html)
        cli = Path(__file__).resolve().parents[1] / "bin/etxm"
        plan = subprocess.check_output([cli, "setup", "--json"], cwd=self.root)
        self.assertEqual(tuple(json.loads(plan)["steps"]), studio_guide.STEPS)
        self.assertNotIn(self.owner.encode(), plan)

    def test_cli_targets_only_the_requested_action(self):
        self.assertEqual(setup([]), ["setup", "--step", "resume"])
        self.assertEqual(setup(["--step", "models"]), ["setup", "--step", "models"])
        self.assertEqual(setup(["--agent", "codex"]), ["sync", "pair"])
        with patch("shutil.which", return_value="/example/hermes"), patch("os.execv", side_effect=SystemExit) as run:
            with self.assertRaises(SystemExit):
                setup(["--agent", "hermes"])
            run.assert_called_once_with("/example/hermes", ["/example/hermes", "etxm", "pair", "--workspace", str(Path.cwd())])

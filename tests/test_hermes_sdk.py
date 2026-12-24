"""A real disposable Studio with the upstream Python SDK's TestHost in a separate interpreter."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import TestCase, skipUnless

import test_device_pairing as fixture


@skipUnless(os.environ.get("HERMES_SDK_CHECKOUT"), "set HERMES_SDK_CHECKOUT to a trusted SDK checkout")
class HermesSDK(TestCase):
    setUp = fixture.PairFlow.setUp
    start = fixture.PairFlow.start
    studio = fixture.PairFlow.studio

    def test_local_pair_recall_consent_and_learning(self):
        sdk = Path(os.environ["HERMES_SDK_CHECKOUT"]).resolve(strict=True)
        project = self.home / "workspace"
        project.mkdir()
        self.store.save(self.store.auth(self.owner), dict(title="青枫排期", body="青枫排期的验收日是周五", kind="fact"))
        self.local.post("/v1/studio/learning", headers=fixture.bearer(self.owner),
                        json=dict(op="settings", version=0, enabled=True, policy="balanced",
                                  model="rules", threshold=.94)).raise_for_status()
        env = dict(HOME=str(self.home), HERMES_HOME=str(self.home / "hermes"), PATH=os.defpath)
        script = Path(__file__).with_name("hermes_sdk_host.py").resolve()
        with subprocess.Popen([sdk / ".venv/bin/python", "-IB", script, sdk, self.url, project],
                              env=env, cwd=project, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as child:
            try:
                child.stdin.write(json.dumps(self.start()) + "\n")
                child.stdin.flush()
                pin = child.stdout.readline().strip()
                self.assertTrue(len(pin) == 6 and pin.isdigit())
                self.studio("pair_approve", pair=self.ident, pin=pin).raise_for_status()
                child.stdin.write("approved\n")
                child.stdin.flush()
                self.assertEqual(child.wait(timeout=20), 0)
            finally:
                if child.poll() is None:
                    child.terminate()
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM learn_events").fetchone()[0], 1)

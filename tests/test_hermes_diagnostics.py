"""Synthetic identities and real provider boundaries, never the installed profile."""
import json
from unittest import TestCase
from unittest.mock import patch

from adapters.eternityx.diagnostics import History
from test_bridge_branch import context
import test_bridge_hermes_checkout as host


class Diagnostics(TestCase):
    def setUp(self):
        self.lab = host.LocalCheckout()
        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()
        self.p = self.lab.provider()
        self.query = "继续春水"
        self.p.on_turn_start(1, self.query)

    def call(self, name="diagnose", args=None, **kwargs):
        return json.loads(self.p.handle_tool_call("eternityx_" + name, args or {}, **kwargs))

    def test_tools_and_redaction(self):
        with patch.object(self.p.api, "request", return_value=context(self.lab.item)):
            text = self.p.prefetch(self.query)
        self.assertTrue(text)
        with patch.object(self.p.api, "request", return_value=dict(version=1, tools=[], member="private")):
            report = self.call()
            names = {s["function"]["name"] for s in self.p.get_tool_schemas()}
        self.assertTrue({"eternityx_diagnose", "eternityx_feedback"} <= names)
        self.assertEqual(report["connection"], "ok")
        self.assertEqual(report["api_version"], 1)
        for marker in (self.query, self.lab.item["content"], "private", self.lab.options["token"]):
            self.assertNotIn(marker, str(report))
        row = report["current"]
        self.assertEqual((row["prepared"], row["returned"], row["chars"]), (1, 1, len(text)))
        args = dict(event=row["event"], reason="wrong_project")
        for _ in range(2):
            self.assertTrue(self.call("feedback", args)["recorded"])
        self.assertEqual(self.p._history.report()["feedback"], {"wrong_project": 1})
        for bad in (dict(args, reason="free text"), dict(args, text="private"), dict(args, event="x")):
            self.assertIn("error", self.call("feedback", bad))
        self.p.on_session_switch("other")
        self.p.on_turn_start(2, self.query)
        self.assertIn("error", self.call("feedback", args))
        self.assertIsNone(self.p._history.report()["current"])

    def test_errors_and_denied_calls(self):
        for n, (effect, state) in enumerate(((TimeoutError(), "timeout"), (OSError(), "error"),
                                              (dict(text="", items=[]), "empty"),
                                              (dict(text="", items=[{}]), "filtered")), 2):
            self.p.on_turn_start(n, self.query)
            with patch.object(self.p.api, "request", side_effect=[effect]):
                self.assertEqual(self.p.prefetch(self.query), "")
            self.assertEqual(self.p._history.report()["current"]["state"], state)
        with patch.object(self.p.api, "request") as send:
            for kw in (dict(session_id="other"), dict(author_id="other"), dict(is_bot=True)):
                self.assertIn("error", self.call(**kw))
            send.assert_not_called()
        with patch.object(self.p.api, "request", side_effect=OSError("secret")):
            self.assertEqual(self.call()["connection"], "unavailable")

    def test_late_prefetch_is_discarded(self):
        def switch(*args, **kwargs):
            self.p.on_session_switch("new-session")
            return context(self.lab.item)
        with patch.object(self.p.api, "request", side_effect=switch):
            self.assertEqual(self.p.prefetch(self.query), "")
        self.assertIsNone(self.p._history.report()["current"])

    def test_expiry_and_feedback(self):
        history = History()
        history.record("empty", 5, 0, 0, 0)
        event = history.report()["current"]["event"]
        self.assertIn("error", history.feedback(event, "useful"))
        self.assertTrue(history.feedback(event, "missed")["recorded"])
        for _ in range(32):
            history.record("prepared", 1, 1, 1, 8)
        self.assertEqual(history.report()["states"], {"prepared": 32})
        self.assertIn("error", history.feedback(event, "missed"))

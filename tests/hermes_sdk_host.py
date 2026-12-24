"""SDK contract test. Route the SDK HTTP test double only to the disposable loopback gateway."""
import base64
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

_, sdk, gateway, workspace = sys.argv
sys.path[:0] = [sdk, str(Path(__file__).resolve().parents[1] / "plugins/hermes")]
from hermes_sdk import CliUI, turn
from hermes_sdk.services import HttpResponse
from hermes_sdk.testing import FakeSecrets, FakeServices, TestHost
from eternityx import plugin, SECRET


class Loopback:
    seen = []

    def request(self, method, url, headers, json, timeout):
        import json as codec
        target = urlsplit(gateway)
        assert target.hostname == "127.0.0.1"
        assert url.startswith("https://studio.example/v1/")
        path = urlsplit(url).path
        assert "Do not send history." not in str(json)
        self.seen.append(path)
        if path == "/v1/device/pair" and json == {} and not getattr(self, "claimed", False):
            self.claimed = True
            value = re.search(r"\b\d{6}\b", host.echoed[-1])[0]
            print(value, flush=True)
            assert sys.stdin.readline().strip() == "approved"
        conn = HTTPConnection(target.hostname, target.port, timeout=timeout)
        try:
            conn.request(method, path, None if json is None else codec.dumps(json).encode(),
                         dict(headers, **{"Content-Type": "application/json"}))
            with conn.getresponse() as response:
                return HttpResponse(response.status, dict(response.getheaders()), response.read())
        finally:
            conn.close()


code = json.loads(sys.stdin.readline())
def ask(prompt, default, secret):
    assert secret == ("code" in prompt)
    return code if secret else "https://studio.example"


http = Loopback()
store = FakeSecrets(declared={SECRET})
services = FakeServices(secrets=store, session_id="demo", cwd=workspace, surface="cli", http=http)
ui = CliUI(None, None, ask, lambda prompt, default: True, None)
with TestHost(plugin, plugin_id="eternityx", services=services, ui=ui, interrupt_after=3) as host:
    assert host.run_command("eternityx status").status == 1
    result = host.run_command("eternityx pair", ["--workspace", workspace])
    assert result.status == 0, result.text
    assert host.run_command("eternityx pair").status == 1
    assert host.run_command("eternityx status").status == 0
    history = [{"role": "user", "content": "Do not send history."}]
    base = dict(session_id="demo", platform="cli", conversation_history=history)
    query = dict(base, user_message="青枫排期的验收日是什么时候？", turn_id="a", is_first_turn=True)
    start = len(http.seen)
    assert code not in store.get(SECRET)
    other = FakeServices(profile="another", secrets={SECRET: store.get(SECRET)},
                         session_id="demo", cwd=workspace, surface="cli", http=http)
    with TestHost(plugin, plugin_id="eternityx", services=other) as different:
        assert different.fire_hook(turn.before_start, query) == [None]
    services.session.cwd = str(Path(workspace).parent)
    assert host.fire_hook(turn.before_start, query) == [None]
    services.session.cwd = workspace
    for override in (dict(parent_session_id="parent"), dict(sender_id="third-party"), dict(platform="cron"),
                     dict(user_message="本轮不要召回，也不要记住。")):
        assert host.fire_hook(turn.before_start, dict(query, **override)) == [None]
    assert len(http.seen) == start
    assert host.call_tool("eternityx_diagnose") == {"error": "unavailable"}
    recalled = host.fire_hook(turn.before_start, query)
    assert recalled[0] and "周五" in recalled[0]["context"], http.seen
    def diagnose():
        return host.call_tool("eternityx_diagnose")

    first = diagnose()["current"]
    assert first["state"] == "prepared" and first["prepared"] == first["returned"] == 1
    assert first["chars"] == len(recalled[0]["context"])
    start = len(http.seen)
    feedback = dict(event=first["event"], reason="useful")
    assert host.call_tool("eternityx_feedback", feedback)["recorded"]
    report = diagnose()
    assert report["current"]["feedback"] == "useful"
    assert all(s not in json.dumps(report, ensure_ascii=False) for s in
               ("青枫", "周五", "demo", "rka_", workspace, "studio.example", "Do not send history."))
    denied = {"error": "unavailable"}
    alternate = Path(workspace) / "inside"
    alternate.mkdir()
    services.session.cwd = str(alternate)
    assert diagnose() == denied and host.call_tool("eternityx_feedback", feedback) == denied
    services.session.cwd = workspace
    grant = store.get(SECRET)
    altered = dict(json.loads(base64.urlsafe_b64decode(grant)), proof="")
    store.set(SECRET, base64.urlsafe_b64encode(json.dumps(altered).encode()).decode())
    assert diagnose() == denied
    store.set(SECRET, grant)
    sibling = FakeServices(session_id="sibling", secrets={SECRET: grant}, profile_home=services.profile_home,
                           cwd=workspace, surface="cli", http=http)
    with TestHost(plugin, plugin_id="eternityx", services=sibling) as other_host:
        assert other_host.call_tool("eternityx_diagnose") == denied
        assert other_host.call_tool("eternityx_feedback", feedback) == denied
    assert host.call_tool("eternityx_feedback", dict(feedback, reason="private detail")) == {"error": "invalid_arguments"}
    assert len(http.seen) == start
    assert store.get(SECRET) == grant
    assert diagnose() == report

    # Force a newer turn to finish while the first request is still outstanding.
    def overlap(*args, **kwargs):
        with patch.object(http, "request", side_effect=TimeoutError("private detail")):
            host.fire_hook(turn.before_start, dict(query, turn_id="new"))
        return Loopback.request(http, *args, **kwargs)

    with patch.object(http, "request", side_effect=overlap):
        assert host.fire_hook(turn.before_start, dict(query, turn_id="old")) == [None]
    report = diagnose()
    assert report["current"]["state"] == "timeout" and report["previous"]["event"] == first["event"]
    assert "private detail" not in str(report)
    assert host.fire_hook(turn.before_start, dict(query, sender_id="third-party")) == [None]
    assert diagnose() == denied
    note = dict(base, user_message="记住：青枫排期的验收代号为海星九号", turn_id="b")
    host.fire_hook(turn.before_start, dict(note, is_first_turn=False))
    for _ in range(2):
        host.fire_hook(turn.reply_ready, dict(note, assistant_response="好的。"))
    assert http.seen.count("/v1/learning") == 1, http.seen
    assert diagnose()["current"]["state"] == "skipped"
    assert host.run_command("eternityx disconnect").status == 0
    assert diagnose() == denied and host.call_tool("eternityx_feedback", feedback) == denied
    assert host.run_command("eternityx status").status == 1
    assert host.fire_hook(turn.before_start, query) == [None]

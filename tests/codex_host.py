"""No model request. Exercise RPCs on the installed Codex app-server in a fresh CODEX_HOME."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path


def run(home):
    env = {
        k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SHELL")
    }
    env.update(CODEX_HOME=str(home), NO_COLOR="1")
    p = subprocess.Popen(
        ["codex", "app-server"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )

    def send(msg):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
        p.stdin.flush()

    counter = 0

    def rpc(method, params):
        nonlocal counter
        counter += 1
        send({"id": counter, "method": method, "params": params})
        while line := p.stdout.readline():
            r = json.loads(line)
            if r.get("id") != counter:
                continue
            if "error" in r:
                raise RuntimeError(r["error"])
            return r["result"]
        raise RuntimeError("Codex disconnected")

    try:
        rpc(
            "initialize",
            {
                "clientInfo": {"name": "eternityx_smoke", "version": "0.1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        send({"method": "initialized"})
        thread = rpc(
            "thread/start",
            {
                "cwd": str(Path.cwd()),
                "ephemeral": True,
                "approvalPolicy": "never",
                "sandbox": "read-only",
            },
        )["thread"]["id"]
        inventory = rpc("mcpServerStatus/list", {"threadId": thread, "serverName": "eternityx"})
        names = set(inventory["data"][0]["tools"])
        print("Codex tools", sorted(names))
        assert "eternityx_search" in names
        hooks = rpc("hooks/list", {"threadId": thread})
        states = [
            h["trustStatus"]
            for row in hooks["data"]
            for h in row["hooks"]
            if h.get("eventName", "").lower() == "userpromptsubmit"
            or "promptsubmit" in json.dumps(h).lower()
        ]
        print("UserPromptSubmit hook trust state:", states)
        assert states

        def call(name, **args):
            r = rpc(
                "mcpServer/tool/call", dict(threadId=thread, server="eternityx", tool=name, arguments=args)
            )
            if r.get("isError"):
                raise RuntimeError("MCP call failed")
            return json.loads(r["content"][0]["text"])

        if os.environ.get("ETERNITYX_TEST_HANDOFF") == "1":
            from host_handoff import QUERY, verify

            assert "eternityx_handoff" in names
            verify(call("eternityx_handoff", **QUERY))
            assert not call("eternityx_handoff", topic=QUERY["topic"])["items"]
        docs = call("eternityx_search", query="青枫样本", target="library")
        assert docs["total"] == 13
        entry = call("eternityx_read", memory_id=docs["items"][0]["id"], target="library")
        assert "独立资料" in entry["body"]
        print("Codex read the synthetic historical source through MCP")
        found = call("eternityx_search", query="海星九号")
        assert any("海星九号" in row["body"] and row["client"] == "Hermes" for row in found["items"]), (
            found
        )
        print("Codex received Hermes record via MCP")
        result = call(
            "eternityx_propose", title="待复核的演示项", body="需要复核的测试资料", event_id="test-draft"
        )
        assert result["status"] == "draft"
        print("Codex proposed a private draft")
    finally:
        p.terminate()
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


if __name__ == "__main__":
    signal.alarm(60)
    run(Path(sys.argv[1]).resolve())

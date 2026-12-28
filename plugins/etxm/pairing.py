"""Local first-run UI. Only the project directory crosses the MCP boundary."""
import fcntl
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time

from adapters import device_mcp as wire
from adapters.codex_hook import workspace


def validate_folder(profile):
    folder = profile.parent
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or folder.resolve() != folder or
            info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError()


def save(profile, config):
    validate_folder(profile)
    with tempfile.NamedTemporaryFile(dir=profile.parent, mode="w") as out:
        json.dump(config, out)
        out.flush()
        os.fsync(out.fileno())
        os.link(out.name, profile)  # Atomic publish without replacing an existing identity.


def verify(config):
    endpoint = wire._endpoint(config)
    def call(method, params, number=None, version=None):
        packet = dict(jsonrpc="2.0", method=method, params=params)
        if number is not None:
            packet["id"] = number
        reply = wire._post(endpoint, "/mcp", config["token"], packet, version)
        if number is not None:
            return reply["result"]
    init = call("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                clientInfo=dict(name="EternityX Codex", version="1")), 1)
    version = init["protocolVersion"]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version):
        raise ValueError()
    call("notifications/initialized", {}, version=version)
    tools = call("tools/list", {}, 2, version)["tools"]
    if not {"eternityx_capabilities", "eternityx_read", "eternityx_search"} <= {t["name"] for t in tools}:
        raise ValueError()


class Pair:
    def __init__(self, profile, project):
        self.profile = profile
        self.project = project
        self.secret = secrets.token_urlsafe(32)
        self.status = dict(state="ready")
        self.deadline = time.monotonic() + 600

    def pin(self, value):
        self.status = dict(state="waiting", pin=value)

    def exchange(self, data):
        try:
            url = data["url"].strip().removesuffix("/")
            grant = wire.connect(dict(url=url, key=data["code"].strip(), channel="codex", program="Codex"),
                                 pairing=True, show_pin=self.pin)
            self.status = dict(state="checking")
            learning = data["learning"] and bool(grant["learning_proof"])
            config = dict(url=url, token=grant["token"], capture="off", allow_consult=True,
                          learning=learning, cwds=[str(self.project)], learning_identity="codex_desktop",
                          codex_home=str(self.profile.parent.parent))
            if learning:
                config["learning_proof"] = grant["learning_proof"]
            if workspace(self.project) != self.project:
                raise ValueError()
            verify(config)
            save(self.profile, config)
            self.status = dict(state="done", user=grant["user"], project=grant["project"], learning=learning)
        except Exception:
            self.status = dict(state="failed", issued=self.status["state"] == "checking")
        self.deadline = time.monotonic() + 30


class Page(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def reply(self, status, body=b"", mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if "http://" + self.headers.get("Host", "") != self.server.origin:
            return self.reply(403)
        if self.path not in ("/", "/pair.js"):
            return self.reply(404)
        file = "pair.html" if self.path == "/" else "pair.js"
        self.reply(200, Path(__file__).with_name(file).read_bytes(),
                   "text/html" if file.endswith(".html") else "text/javascript")

    def do_POST(self):
        pair = self.server.pair
        if ("http://" + self.headers.get("Host", "") != self.server.origin or
                self.headers.get("Origin") != self.server.origin or
                self.headers.get("Content-Type") != "application/json" or
                self.headers.get("X-Pair") != pair.secret):
            return self.reply(403)
        try:
            n = int(self.headers["Content-Length"])
            if not 0 < n <= 2048 or "Transfer-Encoding" in self.headers:
                raise ValueError()
            data = json.loads(self.rfile.read(n))
            if self.path == "/start" and pair.status["state"] == "ready":
                if (type(data["learning"]) is not bool or data["confirm"] is not True or
                        not re.fullmatch(r"rka_once_[a-zA-Z0-9_-]{39}", data["code"].strip())):
                    raise ValueError()
                wire._endpoint(dict(url=data["url"].strip()))
                pair.status = dict(state="connecting")
                threading.Thread(target=pair.exchange, args=(data,), daemon=True).start()
            elif self.path != "/status":
                return self.reply(409)
            self.reply(200, wire._encode(dict(pair.status, folder=str(pair.project))))
        except (ValueError, TypeError, KeyError, AttributeError):
            self.reply(400)


def local_server(profile, project):
    server = HTTPServer(("127.0.0.1", 0), Page)
    server.origin = "http://127.0.0.1:%d" % server.server_port
    server.pair = Pair(profile, workspace(project))
    server.timeout = 1
    server.handle_error = lambda *_: None
    return server


def launch(profile, project, *, interactive=False):
    if not project.is_absolute() or os.path.lexists(profile):
        raise ValueError()
    profile.parent.mkdir(mode=0o700, exist_ok=True)
    validate_folder(profile)
    lock = os.open(profile.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        server = local_server(profile, project)
    except BaseException:
        os.close(lock)
        raise
    link = server.origin + "/#" + server.pair.secret

    def run():
        try:
            with server:
                while time.monotonic() < server.pair.deadline:
                    server.handle_request()
        finally:
            os.close(lock)

    if interactive:
        print("请用本机浏览器打开此临时页面，不要转发链接", link, flush=True)
        run()
    else:
        try:
            opener = "/usr/bin/open" if sys.platform == "darwin" else "xdg-open"
            subprocess.run([opener, link], check=True, timeout=8, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except BaseException:
            server.server_close()
            os.close(lock)
            raise
        threading.Thread(target=run, daemon=True).start()


TOOL = dict(name="eternityx_connect", description="Open local pairing only on explicit request. Never pass credentials.",
            inputSchema=dict(type="object", properties=dict(workspace=dict(type="string",
                description="Absolute current project directory on this host")), required=["workspace"],
                additionalProperties=False))


def setup_server(profile, *, short=False):
    tool = dict(TOOL, name="etxm_connect") if short else TOOL
    """One local tool before pairing. A fresh session negotiates directly with the server."""
    initialized = False
    for raw in sys.stdin.buffer:
        uid = None
        try:
            if len(raw) > 65536:
                raise ValueError()
            packet = json.loads(raw)
            if not isinstance(packet, dict) or packet.get("jsonrpc") != "2.0":
                raise ValueError()
            if "id" not in packet:
                continue
            if type(packet["id"]) not in (str, int) or wire._SECRET.search(raw.decode()):
                raise ValueError()
            uid, method = packet["id"], packet["method"]
            params = packet.get("params", {})
            if method == "initialize":
                version = params["protocolVersion"]
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version):
                    raise ValueError()
                result = dict(protocolVersion=version, capabilities=dict(tools={}),
                              serverInfo=dict(name="eternityx-setup", version="1"))
                initialized = True
            elif method == "ping":
                result = {}
            elif initialized and method == "tools/list":
                result = dict(tools=[tool])
            elif initialized and method == "tools/call" and params["name"] in ("etxm_connect", TOOL["name"]):
                args = params["arguments"]
                if set(args) != {"workspace"}:
                    raise ValueError()
                if profile.exists():
                    msg = "已配对。请打开新对话加载记忆工具。"
                else:
                    launch(profile, Path(args["workspace"]))
                    msg = "请在本机浏览器完成配对，返回原 EternityX Memory 核对设备并确认。不要在对话中发送任何码。完成后打开新对话。"
                result = dict(content=[dict(type="text", text=msg)])
            else:
                wire._send(dict(jsonrpc="2.0", id=uid, error=dict(code=-32601, message="Method not found")))
                continue
            wire._send(dict(jsonrpc="2.0", id=uid, result=result))
        except Exception:
            wire._send(dict(jsonrpc="2.0", id=uid, error=dict(code=-32000,
                       message="请检查已打开的配对页、当前项目目录及本机浏览器，或在本机终端运行插件的 bridge pair。")))

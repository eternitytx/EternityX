"""One host-managed secret binds the endpoint, client and opt-in to a single profile."""
import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit

from hermes_sdk import CliResult

SECRET = "ETERNITYX_HERMES_GRANT"


def endpoint(value):
    value = value.strip().removesuffix("/")
    if (not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", value)
            or not urlsplit(value).hostname or urlsplit(value).port == 0):
        raise ValueError()
    return value


def workspace(value):
    root = Path(value).expanduser()
    if not root.is_absolute():
        raise ValueError()
    root = root.resolve(strict=True)
    if (not root.is_dir() or Path.home().resolve().is_relative_to(root)
            or root == Path(root.anchor) or not str(root).isprintable()):
        raise ValueError()
    return root


def owner(services):
    ref = [str(services.profile_home.resolve()), services.profile]
    return hashlib.sha256(json.dumps(ref).encode()).hexdigest()


def recall_header(grant, session, turn, payload):
    """Self-contained SDK counterpart of the server's verify_turn. Never send the pairing proof."""
    if not grant.proof or not all(isinstance(value, str) and 0 < len(value) <= 256
                                  and value.isprintable() and value == value.strip() for value in (session, turn)):
        return None
    raw = json.dumps(["hermes-sdk", session, turn], ensure_ascii=False, separators=(",", ":"))
    complete = hmac.digest(grant.scope.encode(), raw.encode(), "sha256").hex()
    prefix = f"L1.{int(time.time() * 1000)}.hermes.-.{complete}"
    data = json.dumps(["eternityx-turn-v1", prefix, payload["query"], payload.get("branch", ""), payload["limit"]],
                      separators=(",", ":"))
    verifier = hashlib.sha256(grant.proof.encode("ascii")).hexdigest()
    return prefix + "." + hmac.digest(verifier.encode("ascii"), data.encode(), "sha256").hex()


def request(services, url, route, token, payload=None, *, proof=None, timeout=3, signed=None):
    from .sync_version import HEADER, VERSION
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json", HEADER: "hermes/" + VERSION}
    if proof:
        headers["X-EternityX-Learning-Proof"] = proof
    if signed and route == "context":
        headers["X-EternityX-Turn"] = signed
    response = services.http.request("GET" if payload is None else "POST", url + "/v1/" + route,
                                     headers=headers, json=payload, timeout=timeout)
    if response.status != 200 or len(response.body) > 262144:
        raise ValueError()
    reply = response.json()
    if not isinstance(reply, dict):
        raise ValueError()
    return reply


@dataclass(frozen=True, repr=False)
class Grant:
    server: str
    token: str
    proof: str
    root: str
    profile: str
    client: str
    member: str
    project: str
    path: Path = field(init=False)
    scope: str = field(init=False)

    def check(self, services):
        if (self.profile != owner(services) or endpoint(self.server) != self.server
                or not re.fullmatch(r"rka_[a-zA-Z0-9_-]{44}", self.token)
                or self.token.startswith(("rka_once_", "rka_wait_"))
                or not re.fullmatch(r"[a-f0-9]{32}", self.client)
                or not re.fullmatch(r"(?:[a-f0-9]{64})?", self.proof)
                or not all(isinstance(x, str) and x.strip() and x.isprintable()
                           for x in (self.member, self.project))
                or str(workspace(self.root)) != self.root):
            raise ValueError()
        object.__setattr__(self, "scope", hashlib.sha256(self.encode().encode()).hexdigest())
        object.__setattr__(self, "path", services.data_dir / "session")
        return self

    @property
    def cwds(self):
        return [self.root]

    def encode(self):
        raw = {k: v for k, v in vars(self).items() if k not in ("path", "scope")}
        return base64.urlsafe_b64encode(json.dumps(raw, sort_keys=True).encode()).decode()

    @classmethod
    def load(cls, services):
        value = services.secrets.get(SECRET)
        if not value or len(value) > 16384:
            return None
        return cls(**json.loads(base64.b64decode(value, altchars=b"-_", validate=True))).check(services)

    def verify(self, services):
        reply = request(services, self.server, "capabilities", self.token)
        if (reply.get("member") != self.member or reply.get("project") != self.project
                or reply.get("private") is not True):
            raise ValueError()


def pair(ctx, args):
    """Interactive CLI only. Neither the MCP nor a slash command can request a code."""
    s = ctx.services
    issued = False
    try:
        if ctx.ui is None or s.process_role != "cli":
            return CliResult("Pair from a local interactive terminal.", 1)
        if s.secrets.get(SECRET):
            return CliResult("This profile already has an EternityX grant. No changes made.", 1)
        root = workspace(args.get("workspace") or Path.cwd())
        server = endpoint(ctx.ui.ask("EternityX HTTPS server") or "")
        if not ctx.ui.confirm(f"Allow automatic recall from {server} for {root} and its subdirectories?"):
            return CliResult("Pairing cancelled.", 1)
        learn = ctx.ui.confirm("Allow automatic learning here under your Studio policy?", default=False)
        code = (ctx.ui.ask("One-time Studio pairing code", secret=True) or "").strip()
        if not re.fullmatch(r"rka_once_[A-Za-z0-9_-]{39}", code):
            return CliResult("Invalid one-time code. Generate a new code in Studio.", 1)
        install = secrets.token_hex(16)
        pending = request(s, server, "device/pair", code, dict(installation=install, channel="hermes",
                          program="Hermes", profile="Hermes", agent="EternityX SDK"), timeout=10)
        ticket, pin = pending["ticket"], pending["pin"]
        if not re.fullmatch(r"rka_wait_[A-Za-z0-9_-]{39}", ticket) or not re.fullmatch("[0-9]{6}", pin):
            raise ValueError()
        ctx.echo(f"Check the account, project and device in the original Studio window. Enter {pin} there.")
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            if ctx.wait(2):
                return CliResult("Cancelled. Close the pairing dialog in Studio.", 1)
            result = request(s, server, "device/pair", ticket, {}, timeout=8)
            if result.get("status") == "waiting":
                continue
            if result.get("status") != "connected":
                raise ValueError()
            issued = True
            if result["channel"] != "hermes" or (learn and not result["learning_proof"]):
                raise ValueError()
            grant = Grant(server, result["token"], result["learning_proof"] if learn else "",
                          str(root), owner(s), result["client"], result["user"], result["project"]).check(s)
            grant.verify(s)
            if s.secrets.get(SECRET):
                raise ValueError()
            s.secrets.set(SECRET, grant.encode())
            return CliResult("Paired. Start a new Hermes chat in the approved workspace. " +
                             ("Learning follows Studio policy." if learn else "Automatic learning is off."))
    except Exception:
        if issued:
            return CliResult("Could not verify or store the grant. Revoke the new device in Studio.", 1)
    return CliResult("Pairing failed or expired. Check HTTPS access and Studio device status.", 1)

"""Owner-installed inference on one pinned private IP.

Unattended callers need a separate purpose grant from lan_control. Only
the server terminal can provision a destination. Browsers see a revocable slot,
never its address or credential. No redirects, proxies, DNS or fallback routes.
"""

import argparse
import http.client
import ipaddress
import json
import re
import secrets
from urllib.parse import urlsplit

import agent_models as models
import model_gateway as gateway
from vault import Vault, canonical, prompt

_NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def endpoint(base, *, plaintext=False):
    """Explicit opt-in for HTTP on a trusted LAN, never in the web gateway."""
    try:
        p = urlsplit(base)
        ip = ipaddress.IPv4Address(p.hostname)
        if (p.scheme in ("http", "https") and p.port and p.path == "/v1"
                and base == f"{p.scheme}://{ip}:{p.port}/v1"
                and (str(ip) == "127.0.0.1" or
                     ((p.scheme == "https" or plaintext) and
                      any(ip in net and ip not in (net.network_address, net.broadcast_address)
                          for net in _NETWORKS)))):
            return p
    except (ValueError, TypeError, AttributeError):
        pass
    raise ValueError("需要明确的内网 IPv4、端口和 /v1 路径。明文局域网需单独确认。")


def _request(route, body=None, check=None, *, timeout=22):
    p = endpoint(route["base"], plaintext=route["plaintext"])
    transport = http.client.HTTPSConnection if p.scheme == "https" else http.client.HTTPConnection
    conn = transport(p.hostname, p.port, timeout=min(45, max(.05, timeout)) if body else 5)
    try:
        data = canonical(body) if body else None
        conn.connect()
        if check:
            check()  # Revalidate after connecting but before transmitting headers or text.
        conn.request("POST" if body else "GET", "/v1/chat/completions" if body else "/v1/models",
                     data, {"Content-Type": "application/json", "Accept-Encoding": "identity",
                            "Authorization": "Bearer " + route["key"]})
        with conn.getresponse() as res:
            if res.status != 200:
                raise models.CallError({401: "auth", 403: "auth", 429: "rate"}.get(res.status, "model"))
            raw = res.read(models.MAX_REPLY + 1)
            if len(raw) > models.MAX_REPLY or res.getheader("Content-Encoding", "identity") != "identity":
                raise models.CallError("invalid")
            return raw
    except TimeoutError:
        raise models.CallError("timeout") from None
    except (OSError, http.client.HTTPException):
        raise models.CallError("network") from None
    finally:
        conn.close()


def _connection(who, route):
    endpoint(route["base"], plaintext=route["plaintext"])
    if (not re.fullmatch(r"lan-[a-f0-9]{32}", route["slot"])
            or not gateway.valid_id(route["model"], route["key"])):
        raise PermissionError
    return gateway.connection(who, route["slot"], route)


def install(base, model, key, *, plaintext=False):
    from local_keys import identity

    endpoint(base, plaintext=plaintext)
    if not re.fullmatch(r"[!-~]{1,4096}", key) or not gateway.valid_id(model, key):
        raise ValueError("无效的模型标识或凭据。")
    who = identity(Vault().root)[::-1]
    route = dict(base=base, model=model, key=key, plaintext=plaintext, wire="flash",
                 account="", slot="lan-" + secrets.token_hex(16))
    catalog = json.loads(_request(route))
    if not any(isinstance(item, dict) and item.get("id") == model for item in catalog["data"]):
        raise ValueError("此服务未提供指定的模型。")
    connection = _connection(who, route)
    with gateway.registry(who, write=True) as state:
        # Deliberately outside 'routes': only purpose-pinned jobs can use this slot.
        state["local_ask"] = route
    return connection


def selected(queue, who):
    if gateway.eligible(queue, who):
        try:
            with gateway.registry(who) as state:
                if state.get("local_ask"):
                    return _connection(who, state["local_ask"])
        except Exception:
            return None  # Missing, unverified or revoked profile. Never try a cloud route.


def send(model, message, check, *, timeout=22):
    try:
        with gateway.registry(model.who) as state:
            route = state["local_ask"]
            if _connection(model.who, route) != model:
                raise PermissionError
    except Exception:
        raise models.CallError("stale") from None
    _, body = models.role_payload("flash", model, message)

    def before_send():
        # Resolve the latest credential protection markers on the complete payload.
        if hasattr(models, "_guard_dispatch"):
            models._guard_dispatch(body)
        check()

    raw = _request(route, body, before_send, timeout=timeout)
    return models.decode("flash", raw, route["key"], expected_model=model.model)


def main():
    from local_keys import identity

    parser = argparse.ArgumentParser(description="Configure Studio Ask for the active owner only.")
    parser.add_argument("--base")
    parser.add_argument("--model")
    parser.add_argument("--allow-lan-http", action="store_true")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    if args.remove:
        with gateway.registry(identity(Vault().root)[::-1], write=True) as state:
            state.pop("local_ask", None)
        return
    if not (args.base and args.model):
        parser.error("set --base and --model or use --remove")
    try:
        endpoint(args.base, plaintext=args.allow_lan_http)
        result = install(args.base, args.model, prompt(False).decode("ascii"),
                         plaintext=args.allow_lan_http)
    except Exception:
        parser.error("未保存。请核对地址、传输方式、模型 ID 和凭据。")
    print("Studio 已绑定", result.model)


if __name__ == "__main__":
    main()

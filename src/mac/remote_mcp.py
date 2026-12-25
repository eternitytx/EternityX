"""Streamable HTTP setup. Child credentials stay in private local files."""
import json
import os
import re

from mac import codex_setup as setup


def verify(profile):
    from adapters.device_mcp import _endpoint, _post
    endpoint = _endpoint(profile)
    version = "2025-06-18"

    def rpc(method, params, number=None):
        packet = dict(jsonrpc="2.0", method=method, params=params)
        if number is not None:
            packet["id"] = number
        result = _post(endpoint, "/mcp", profile["token"], packet,
                       None if method == "initialize" else version)
        if number is not None:
            setup.need(result.get("id") == number, "MCP 响应不匹配")
            return result["result"]

    version = rpc("initialize", dict(protocolVersion=version, capabilities={},
                  clientInfo=dict(name="EternityX setup", version="1")), 1)["protocolVersion"]
    setup.need(re.fullmatch(r"\d{4}-\d{2}-\d{2}", version), "MCP 协议版本异常")
    rpc("notifications/initialized", {})
    tools = rpc("tools/list", {}, 2)["tools"]
    names = {t["name"] for t in tools}
    setup.need({"eternityx_capabilities", "eternityx_read", "eternityx_search"} <= names, "缺少基础工具")
    return names


def headers_script(path, url, *, short=False):
    namespace = '"X-ETXM-Namespace": "etxm", ' if short else ""
    # No token in config.toml, process arguments or the helper's source.
    return f'''#!/usr/bin/python3 -I
import json, os, stat, sys
from pathlib import Path
p = Path({str(path)!r})
if sys.stdout.isatty() or p.resolve() != p:
    sys.exit(1)
with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
    st = os.fstat(stream.fileno())
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or st.st_mode & 0o077:
        sys.exit(1)
    profile = json.load(stream)
if profile["url"].rstrip("/") != {url!r}:
    sys.exit(1)
print(json.dumps({{{namespace}"Authorization": "Bearer " + profile["token"]}}))
'''


def codex(host, access, url, *, previous=None):
    import tomllib
    config = host.home / "config.toml"
    text = host.get(config) or ""
    data = tomllib.loads(text)
    servers = data.get("mcp_servers", {})
    setup.need(not {"etxm", "eternityx"}.issubset(servers), "保留已有多套 MCP 配置")
    name = "eternityx" if "eternityx" in servers else "etxm"
    current = servers.get(name)
    helper = host.home / "eternityx-http-headers"
    code = headers_script(access, url, short=name == "etxm")
    prior = host.get(helper)
    setup.need(prior is None or prior == code, "已有不同的凭据助手")
    new = dict(url=url + "/mcp", http_headers_helper=str(helper),
               startup_timeout_sec=25, tool_timeout_sec=90)
    if current and current != new:
        setup.need(previous is not None and current == previous, "保留已有 MCP 连接")
        pattern = rf'(?ms)^[ \t]*\[mcp_servers\.{name}\][ \t]*\n.*?(?=^\[|\Z)'
        text, count = re.subn(pattern, "", text)
        setup.need(count == 1, "无法单独替换旧的 EternityX 配置")
    if current != new:
        text += f"\n[mcp_servers.{name}]\n" + "".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in new.items())
        data.setdefault("mcp_servers", {})[name] = new
        setup.need(tomllib.loads(text) == data, "其他配置发生变化")
    if prior is None:
        host.put(helper, code, secret=True)
        helper.chmod(0o700)
    setup.need(os.access(helper, os.X_OK) and not helper.stat().st_mode & 0o077, "助手权限异常")
    host.put(config, text)


def hermes_entry(profile, *, short=False):
    # Native provider handles retrieval, automatic learning and offline delivery.
    return dict(url=profile["url"].rstrip("/") + "/mcp",
                headers={"Authorization": "Bearer " + profile["token"], **({"X-ETXM-Namespace": "etxm"} if short else {})},
                tools={"include": ["etxm_capabilities", "etxm_propose"] if short else ["eternityx_capabilities", "eternityx_propose"]})


def hermes(tx, home, profile, old):
    path = home / "config.yaml"
    prior = tx.get(path)
    managed = prior not in (None, "memory:\n  provider: eternityx\n")
    name = "eternityx" if managed and "eternityx" in json.loads(prior).get("mcp_servers", {}) else "etxm"
    config = dict(memory=dict(provider="eternityx"), plugins=dict(enabled=["eternityx"]),
                  mcp_servers={name:hermes_entry(profile, short=name=="etxm")})
    # JSON is a YAML subset. Only manage our own dedicated, isolated profile.
    if managed:
        expected = dict(config, mcp_servers={name:hermes_entry(old, short=name=="etxm")})
        setup.need(json.loads(prior) == expected, "保留自定义的 Hermes 配置")
    tx.put(path, setup.dump(config), secret=True)

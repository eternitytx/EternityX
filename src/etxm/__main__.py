"""EternityX Memory CLI. Keep all authentication in the existing entry points."""
import os
from pathlib import Path
import sys


STEPS = ("welcome", "identity", "appearance", "models", "policy", "agent", "memory")


def setup(args):
    import argparse
    import json
    import shutil

    parser = argparse.ArgumentParser(prog="etxm setup", allow_abbrev=False,
        description="继续本机 EternityX Memory 使用引导。不会自动开启采集、共享或模型外发。")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--step", choices=("resume", *STEPS), default="resume", help="直接进入指定步骤")
    group.add_argument("--json", action="store_true", help="输出给 AI / 脚本的静态配置说明，不涉及账号和凭据")
    group.add_argument("--agent", choices=("codex", "hermes"), help="在当前项目启动插件交互配对")
    options = parser.parse_args(args)
    if options.json:
        print(json.dumps({
            "version": 1, "steps": STEPS, "resume": "etxm setup",
            "models": {"local_search": "no_key", "configure": "etxm setup --step models",
                       "permissions": "etxm setup --step policy"},
            "pair": {name: "etxm setup --agent " + name for name in ("codex", "hermes")},
            "requires_user_confirmation": ["pair", "capture", "sharing", "external_models"],
            "secrets": "Enter only in EternityX Memory or the client pairing UI. Never use chat or command arguments.",
        }))
        return
    if options.agent == "codex":
        return ["sync", "pair"]
    if options.agent == "hermes":
        exe = shutil.which("hermes")
        if not exe:
            parser.error("请先安装支持 SDK 的 Hermes 并启用 EternityX Memory Sync。")
        os.execv(exe, [exe, "etxm", "pair", "--workspace", os.getcwd()])
    return ["setup", "--step", options.step]


def main():
    src = Path(__file__).resolve().parents[1]
    root = src.parent if src.name == "src" else src
    args = sys.argv[1:]
    if not args or args[0] in {"-h", "--help"}:
        print("EternityX Memory | etxm serve | etxm mcp --config PATH | etxm sync [pair|mcp|hook] | etxm studio | etxm setup [--help]")
        return
    if args[0] == "setup":
        args = setup(args[1:])
        if not args:
            return
    if args[0] == "sync":
        mode = args[1:] or ["pair"]
        if mode not in (["pair"], ["hook"], ["mcp"]):
            raise SystemExit("usage: etxm sync [pair|mcp|hook]")
        exe = root / "plugins/etxm/bridge"
        os.execv(exe, [str(exe), "mcp-etxm" if mode == ["mcp"] else mode[0]])
    if args[0] == "mcp":
        target = src / "adapters/mcp_stdio.py"
        args = ["--etxm", *args[1:]]
    else:
        target = src / "eternityx.py"
        if args[0] == "studio":
            args[0] = "open"
    os.execv(sys.executable, [sys.executable, "-EsB", str(target), *args])

if __name__ == "__main__":
    main()

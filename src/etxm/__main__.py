"""EternityX Memory CLI. Keep all authentication in the existing entry points."""
import os
from pathlib import Path
import sys

def main():
    src = Path(__file__).resolve().parents[1]
    root = src.parent if src.name == "src" else src
    args = sys.argv[1:]
    if not args or args[0] in {"-h", "--help"}:
        print("EternityX Memory | etxm serve | etxm mcp --config PATH | etxm sync [pair|mcp|hook] | etxm studio")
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

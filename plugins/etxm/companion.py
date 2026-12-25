"""Prepare a skills-only marketplace for an already connected Codex host."""
import json
import os
from pathlib import Path
import shutil
import tomllib


def prepare(home):
    config = tomllib.loads((home / "config.toml").read_text())
    servers = config.get("mcp_servers", {})
    server = servers.get("etxm") or servers.get("eternityx")
    if not server or server.get("enabled", True) is not True:
        raise SystemExit("No enabled native EternityX MCP server in this Codex home.")
    if config.get("plugins", {}).get("eternityx@eternityx", {}).get("enabled"):
        raise SystemExit("Full plugin already enabled. Resolve duplicate installation first.")
    package = Path(__file__).resolve().parent
    manifest = json.loads((package / "plugin.json").read_text())
    manifest["extensions"]["com.openai"].pop("hooks")
    source = package.parents[1] / ".agents/plugins/marketplace.json"
    market = json.loads(source.read_text())
    market["name"] = "eternityx-companion"
    market["interface"]["displayName"] = "EternityX Memory Sync · Connected"
    dest = home / "eternityx-companion" / manifest["version"]
    target = dest / "plugins/etxm"
    files = {
        dest / ".agents/plugins/marketplace.json": json.dumps(market, ensure_ascii=False),
        target / "plugin.json": json.dumps(manifest, ensure_ascii=False),
        target / "skills/eternityx/SKILL.md": (package / "skills/eternityx/SKILL.md").read_text(),
    }
    if dest.exists():
        if (set(files) != {p for p in dest.rglob("*") if p.is_file()}
                or any(p.read_text() != v for p,v in files.items())):
            raise SystemExit("Companion directory differs. Existing files retained.")
    else:
        dest.mkdir(mode=0o700, parents=True)
        try:
            for path, content in files.items():
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with path.open("x") as out:
                    out.write(content)
        except BaseException:
            shutil.rmtree(dest)
            raise
    return dest


if __name__ == "__main__":
    os.umask(0o077)
    print(prepare(Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve()))

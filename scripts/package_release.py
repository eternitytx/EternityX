"""Package a clean source checkout and the local macOS shortcuts. No data or runtime files."""

import argparse
import hashlib
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.0-beta.1"
DISPLAY = "EternityX Memory 1.0 Beta"
SHORTCUTS = {
    "打开 EternityX.command": "open",
    "接入客户端.command": "setup",
    "关闭 EternityX.command": "stop",
    "添加密钥.command": "add-key",
    "复制 API 密钥.command": "copy-api-key",
    "首次设置管理口令.command": "first-password",
    "查看首次设置码.command": "show-code",
    "打开外网管理.command": "studio-web",
    "打开记忆管家.command": "agent",
    "管理自动记忆.command": "learning",
    "查看全局整理.command": "home",
    "打开图片库.command": "images",
    "查看待核图片.command": "images-review",
    "检查 HTTPS.command": "check-https",
}


# Reject unknown files even if accidentally staged with git add -f.
# Only reviewed README and Studio artwork may enter an archive. Do not allow arbitrary screenshots.
BRAND_ART = {
    "docs/install-codex.svg": "b832284d482de08ac858224f1b24bfe4bd5ef690d6ef14b7b7a135b8c178467f",
    "docs/eternityx.svg": "bb99a65d2e8add8ebe089ca2d3913ba1a2e70dc4f64948acfa83b6fb0a95769e",
    "docs/eternityx-dark.svg": "22cf190d018d0d5e466449960e8263d438eefdec9fbb5b4b4577624bd5cd3436",
    "docs/eternityx-studio.png": "2d84d797ddf6c7b246c2559967729672289808e024b812dc847f8d16f4551ce4",
    "src/studio/day.png": "74da5e85b88c93c277bc7fac70032bf63d5d744dd199ace5802d775ecc89c17e",
    "src/studio/night.png": "f5d17c1456200479cf8d7a8576075f3414ca47b839b1f78aff7fda1c354afaaf",
}
PLUGIN = {
    'bin/etxm', 'bin/etxm-server', 'bin/etxm-sync', 'src/etxm/__init__.py', 'src/etxm/__main__.py',
    ".agents/plugins/marketplace.json", "plugins/etxm/plugin.json",
    "plugins/hermes/etxm/README.md",
    "plugins/hermes/etxm/__init__.py",
    "plugins/hermes/etxm/checkout.py",
    "plugins/hermes/etxm/client.py",
    "plugins/hermes/etxm/connection.py", "plugins/hermes/etxm/sync_version.py",
    "plugins/etxm/runtime/adapters/eternityx/sync_version.py",
    "plugins/hermes/etxm/diagnostics.py",
    "plugins/hermes/etxm/evidence.py",
    "plugins/hermes/etxm/learning.py",
    "plugins/hermes/etxm/plugin.yaml",
    "plugins/hermes/etxm/turn_consent.py",
    "plugins/etxm/mcp.json", "plugins/etxm/hooks/hooks.json",
    "plugins/etxm/skills/eternityx/SKILL.md", "plugins/etxm/bridge",
    "plugins/etxm/connect.py", "plugins/etxm/companion.py",
    "plugins/etxm/pairing.py",
    "plugins/etxm/pair.html",
    "plugins/etxm/pair.js",
    "plugins/etxm/runtime/adapters/__init__.py",
    "plugins/etxm/runtime/adapters/codex_hook.py",
    "plugins/etxm/runtime/adapters/device_mcp.py",
    "plugins/etxm/runtime/adapters/eternityx/__init__.py",
    "plugins/etxm/runtime/adapters/eternityx/activity.py",
    "plugins/etxm/runtime/adapters/eternityx/checkout.py",
    "plugins/etxm/runtime/adapters/eternityx/client.py",
    "plugins/etxm/runtime/adapters/eternityx/delivery.py",
    "plugins/etxm/runtime/adapters/eternityx/evidence.py",
    "plugins/etxm/runtime/adapters/eternityx/learning.py",
    "plugins/etxm/runtime/adapters/eternityx/turn_consent.py",
}
SPECIAL = {
    *PLUGIN, "docs/install.html",
    *("src/chatgpt_extension/" + n for n in ("manifest.json", "popup.html", "popup.js", "worker.js", "capture.js")),
    *BRAND_ART,
    ".github/workflows/server-release.yml", ".gitignore", ".dockerignore", ".env.example", "THIRD_PARTY_NOTICES.md", "Dockerfile", "compose.yaml", "requirements.lock",
    "Start EternityX.command", "LICENSE", "LICENSE.md", "NOTICE", "NOTICE.md",
    "README.md", "README.en.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md",
    "tests/retrieval-acceptance.md", "src/adapters/eternityx/plugin.yaml", "src/mac/build-chatgpt-login", "src/mac/build-draft-receipts",
    "src/mac/build-images", "src/mac/check-https", "src/mac/install-studio-key",
    "src/mac/eternityx", "src/mac/eternityx-key", "src/mac/eternityx-key-save", "src/mac/service",
}
EXTENSIONS = {
    "src/chatgpt_extension": set(),
    ".github": set(), ".github/workflows": set(),
    **{str(folder): set() for name in PLUGIN for folder in Path(name).parents if folder != Path(".")},
    "src": {".py"}, "src/adapters": {".py"}, "src/adapters/eternityx": {".py"},
    "src/mac": {".py", ".swift"}, "src/studio": {".html", ".css", ".js"},
    "examples": {".mjs"}, "tests": {".py", ".mjs", ".cjs"},
    "docs": {".md"}, "scripts": {".py", ".sh"},
}
REQUIRED = {
    "src/studio/guide.js", "src/studio/guide.css", "src/studio_guide.py",
    *PLUGIN, "src/studio_graph.py", "src/studio_timing.py", "docs/install.html",
    *BRAND_ART, "README.en.md",
    "LICENSE", "THIRD_PARTY_NOTICES.md", "scripts/docker.sh",
    "README.md", "src/eternityx.py", "src/deploy_config.py", "src/runtime_config.py", "scripts/package_release.py", "requirements.lock",
    "Dockerfile", "compose.yaml", ".dockerignore", "Start EternityX.command",
    "scripts/launch.py", "scripts/prepare_model.py", "scripts/studio.py", "scripts/mac.sh",
    "src/mac/install_private.py", "src/mac/build_private_kit.py", "src/mac/StudioLogin.swift",
    "src/mac/ChatGPTLogin.swift", "src/mac/Vision.swift", "src/mac/check-https", "src/mac/install-studio-key",
    "src/adapters/eternityx/client.py", "tests/integration.py", "src/studio/index.html",
    "docs/architecture.md", "docs/quickstart.md",
}
SECRET = re.compile(
    rb"rka_[a-zA-Z0-9_-]{44}|rke_[0-9a-f]{64}|sk-[a-zA-Z0-9_-]{30,}|"
    rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----\s+[a-zA-Z0-9+/=]{24,}"
)


def source_path(name):
    path = Path(name)
    if (name not in SPECIAL and
            (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", path.name)
             or path.suffix not in EXTENSIONS.get(str(path.parent), set()))):
        raise ValueError(f"请核实未在打包清单内的文件 {name}")


def source_content(name, data):
    if name in BRAND_ART:
        if hashlib.sha256(data).hexdigest() != BRAND_ART[name]:
            raise ValueError(f"品牌配图已变更，请核对内容及摘要 {name}")
        return
    if b"\x00" in data or SECRET.search(data) or (name in REQUIRED and not data):
        raise ValueError(f"请核实文件内容 {name}")
    data.decode("utf-8")


def check_source(root):
    """Validate a freshly extracted source tree without loading its modules or invoking Git."""
    paths = set()
    for parent, dirs, files in os.walk(root):
        folder = Path(parent)
        if folder == root and ".git" in dirs:
            dirs.remove(".git")
        for name in dirs:
            path = folder / name
            if path.is_symlink() or str(path.relative_to(root)) not in EXTENSIONS:
                raise ValueError(f"发现未知目录或链接 {path.relative_to(root)}")
        for name in files:
            path = folder / name
            relative = str(path.relative_to(root))
            if relative == ".git" or name == ".DS_Store":
                continue
            source_path(relative)
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"发现链接或特殊文件 {relative}")
            source_content(relative, path.read_bytes())
            if relative.startswith("plugins/etxm/runtime/"):
                source = root / "src" / relative.removeprefix("plugins/etxm/runtime/")
                if source.read_bytes() != path.read_bytes():
                    raise ValueError(f"插件内置模块与客户端源码不一致 {relative}")
            paths.add(relative)
    if REQUIRED - paths:
        raise ValueError("缺少必要源码 " + ", ".join(sorted(REQUIRED - paths)))
    return len(paths)


def tracked(revision):
    data = subprocess.check_output(["git", "ls-tree", "-rz", revision], cwd=ROOT)
    paths = set()
    for record in data.rstrip(b"\0").split(b"\0"):
        mode, name = record.decode().split("\t", 1)
        if mode.split()[0] not in ("100644", "100755"):
            raise ValueError("源码包禁止符号链接和子模块")
        source_path(name)
        paths.add(name)
    if REQUIRED - paths:
        raise ValueError("缺少必要源码 " + ", ".join(sorted(REQUIRED - paths)))
    return paths


def shortcut(mode, version):
    if mode == "check-https":
        return (ROOT / "src/mac/check-https").read_text().replace("${0:A:h:h}", "${0:A:h}")
    preamble = """#!/bin/zsh
set -eu
umask 077
export PATH="/usr/bin:/bin:/usr/sbin:/sbin"
here="${0:A:h}"
"""
    web = {"home": "#home", "learning": "#learning", "images": "#images", "agent": "#desk", "studio-web": ""}
    if mode in web or mode in {"first-password", "show-code"}:
        preamble += 'base=$(/usr/bin/python3 -IBS "$here/deploy_config.py" origin)\n'
        if mode in web:
            return preamble + f'exec /usr/bin/open "$base/{web[mode]}"\n'
        flag = "--code" if mode == "show-code" else "--open"
        return preamble + f"""helper="$HOME/Library/Application Support/EternityX Bridge/StudioSetup-beta1"
if [[ ! -x "$helper" || -L "$helper" || ! -O "$helper" ]]; then
  print -u2 "请使用已配对的 Mac 打开首次设置工具。"
  exit 1
fi
exec "$helper" {flag}
"""
    return preamble + f"""unset PYTHONPATH PYTHONHOME ETERNITYX_HOME ETERNITYX_PORT ETERNITYX_MODEL
/usr/bin/python3 -IBS "$here/deploy_config.py" host >/dev/null
cd "${{ETERNITYX_CLIENT_DIR:-$here/EternityX/src}}" || exit 1
action={mode}
if [[ "$action" == "copy-api-key" ]]; then
  exec .runtime/bin/python -EsB http_key.py copy
fi
if [[ "$action" == "open" && "${{1:-}}" == "--check" ]]; then action=check; fi
.runtime/bin/python -EsB preview.py "$action" --release {version} || {{
  if [[ -t 0 ]]; then read -r "?按回车关闭  "; fi
  exit 1
}}
"""


def package(directory):
    if not (ROOT / ".git").exists():
        raise RuntimeError("重新打包需要完整 Git 仓库。解压版可用 python3 -B scripts/package_release.py --check 进行源码检查。")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise RuntimeError("请先确认当前提交和未保存的改动")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    build = subprocess.check_output(["git", "rev-parse", "--short", revision], cwd=ROOT, text=True).strip()
    paths = tracked(revision)
    directory.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(directory)
    with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
        stage = Path(temp)
        archive = stage / f"EternityX-{VERSION}-source.zip"
        subprocess.run(["git", "archive", "--format=zip", "--prefix=EternityX/", "-o", str(archive), revision],
                       cwd=ROOT, check=True)
        with zipfile.ZipFile(archive) as bundle:
            files = {item.filename for item in bundle.infolist() if not item.is_dir()}
            if files != {"EternityX/" + name for name in paths} or bundle.testzip():
                raise ValueError("源码包内容与已审核提交不符")
            (stage / "docs").mkdir(mode=0o700)
            for name in sorted(paths):
                data = bundle.read("EternityX/" + name)
                source_content(name, data)
                if name == "src/deploy_config.py":
                    (stage / "deploy_config.py").write_bytes(data)
                elif name.startswith("docs/"):
                    (stage / name).write_bytes(data)
                elif name == "README.md":
                    (stage / "使用说明.md").write_bytes(data)
        for name, action in SHORTCUTS.items():
            job = stage / name
            job.write_text(shortcut(action, build))
            job.chmod(0o700)
            if Path("/bin/zsh").is_file():
                subprocess.run(["/bin/zsh", "-n", str(job)], check=True)
        with archive.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        (stage / "SHA256SUMS").write_text(digest + "  " + archive.name + "\n")
        size = archive.stat().st_size
        stage.rename(directory)
    print(DISPLAY, VERSION, build, "source checked", size, "bytes")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path, nargs="?", help="新的发布目录，要求干净的 Git 工作树")
    parser.add_argument("--check", action="store_true", help="检查刚解压的源码目录，不需要 Git")
    args = parser.parse_args()
    if args.check == bool(args.directory):
        parser.error("请指定 --check 或发布目录，二选一")
    try:
        if args.check:
            print(DISPLAY, VERSION, "源码结构与常见凭据格式检查通过，文件数", check_source(ROOT))
        else:
            package(args.directory.absolute())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"EternityX · {error}\n")

"""Run the installed client or keep an existing path binding. Codex provides the hook event via stdin."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

# stdio processes may have a filtered environment. Bind to this installation,
# never silently fall back to another CODEX_HOME.
def codex_home():
    package = Path(__file__).resolve().parent
    configured = os.environ.get("CODEX_HOME")
    if len(package.parents) > 4 and package.parents[2].name == "cache" and package.parents[3].name == "plugins":
        installed = package.parents[4]
        if configured and Path(configured).resolve() != installed:
            raise PermissionError("Codex profile mismatch")
        return installed
    return Path(configured or Path.home() / ".codex").resolve()


HOME = codex_home()
PACKAGE = Path(__file__).resolve().parent
PROFILE = HOME / "eternityx-plugin" / "access.json"
BINDING = HOME / "eternityx-plugin-paths.json"


def check(path, *, private=False):
    info = path.lstat()
    if not (path.is_absolute() and stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & (0o077 if private else 0o022)):
        raise PermissionError("Check the local EternityX file owner and permissions.")


def native():
    # Do not load an existing host installation a second time.
    for name in ("config.toml", "hooks.json"):
        path = HOME / name
        if not path.exists():
            continue
        data = path.read_text().lower().replace("etxm", "eternityx")
        if name == "hooks.json" and "eternityx" in data:
            return True
        if ("mcp_servers.eternityx" in data.replace('"', "").replace("'", "").replace(" ", "")
                or ("eternityx" in data and "codex_hook.py" in data)
                or "eternityx@eternityx-companion" in data):
            return True
    return False


def paths(binding):
    root = Path(binding["source"])
    profile = Path(binding["profile"])
    python = Path(binding["python"])
    check(profile, private=True)
    check(root / "adapters/codex_hook.py")
    check(root / "adapters/mcp_stdio.py")
    if not python.is_absolute() or not os.access(python, os.X_OK):
        raise PermissionError("EternityX Python runtime unavailable")
    return python, root, profile


def bind():
    parser = argparse.ArgumentParser(description="Use an existing Codex profile. No credentials are copied.")
    parser.add_argument("--profile", type=Path, required=True)
    args = parser.parse_args(sys.argv[2:])
    if native() or os.path.lexists(PROFILE):
        raise SystemExit("Existing EternityX transport detected. Use the companion installation.")
    root = Path(__file__).resolve().parents[2]
    if (root / "src/adapters").is_dir():
        root = root / "src"
    binding = dict(source=str(root), profile=str(args.profile.expanduser().absolute()), python=sys.executable)
    paths(binding)
    import mcp, starlette  # Require a working EternityX runtime before creating the binding.
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(BINDING, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump(binding, out)


def run(mode):
    short = mode == "mcp-etxm"
    if short:
        mode = "mcp"
    if mode not in ("hook", "mcp", "pair") or native():
        raise ValueError()
    if not os.path.lexists(BINDING):
        sys.path.insert(0, str(PACKAGE))
        sys.path.insert(0, str(PACKAGE / "runtime"))
        from pairing import launch, setup_server, validate_folder
        from adapters import device_mcp
        if not os.path.lexists(PROFILE):
            if mode == "hook":
                print("{}")
            elif mode == "pair":
                launch(PROFILE, Path.cwd(), interactive=True)
            else:
                setup_server(PROFILE, short=short)
            return
        validate_folder(PROFILE)
        check(PROFILE, private=True)
        if mode == "mcp":
            device_mcp.serve(PROFILE, paired=True, short=short)
        elif mode == "hook":
            os.environ["CODEX_HOME"] = str(HOME)
            os.execv(sys.executable, [sys.executable, "-IBS", PACKAGE / "runtime/adapters/codex_hook.py", PROFILE])
        else:
            raise ValueError()
        return
    if mode == "pair" or os.path.lexists(PROFILE):
        raise ValueError()
    check(BINDING, private=True)
    python, root, profile = paths(json.loads(BINDING.read_text()))
    if mode == "hook":
        args = ["-S", root / "adapters/codex_hook.py", profile]
    else:
        args = [root / "adapters/mcp_stdio.py", "--config", profile]
        if short and "--etxm" in args[0].read_text():
            args.append("--etxm")
    os.execv(python, [python, "-I", "-B", *args])


if __name__ == "__main__":
    os.umask(0o077)
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "bind":
        bind()
    else:
        try:
            run(mode)
        except (OSError, ValueError, TypeError, KeyError):
            if mode == "hook":
                print("{}")
            else:
                sys.exit("EternityX plugin unavailable. Check the local profile binding and duplicate connections.")
